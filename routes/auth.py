import secrets
from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash
import pymysql

from db import get_db
from security import (
    check_login_rate_limit,
    clear_login_attempts,
    dashboard_endpoint_for_role,
    get_client_ip,
    record_failed_login,
)
from validators import (
    validate_email,
    validate_name,
    validate_password,
    validate_production_name,
)

auth_bp = Blueprint("auth", __name__)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if g.get("current_user"):
        return redirect(url_for(dashboard_endpoint_for_role(g.current_user["role"])))

    if request.method == "POST":
        identifier = (request.form.get("identifier") or "").strip()
        password = request.form.get("password") or ""

        if not identifier or not password:
            flash("Please enter your email or username and password.", "error")
            return render_template("auth/login.html", identifier=identifier), 400

        conn = get_db()
        ip_address = get_client_ip()
        norm_identifier = identifier.lower() if "@" in identifier else identifier

        allowed, retry_minutes = check_login_rate_limit(conn, norm_identifier, ip_address)
        if not allowed:
            flash(
                f"Too many failed login attempts. Please wait {retry_minutes} minute(s) before trying again.",
                "error",
            )
            return render_template("auth/login.html", identifier=identifier), 429

        user = None
        with conn.cursor() as cursor:
            if "@" in identifier:
                cursor.execute(
                    """
                    SELECT id, role, username, name, email, password_hash, is_blocked
                    FROM users
                    WHERE email = %s AND role IN ('vendor', 'user')
                    LIMIT 1
                    """,
                    (identifier.lower(),),
                )
                user = cursor.fetchone()
            else:
                cursor.execute(
                    """
                    SELECT id, role, username, name, email, password_hash, is_blocked
                    FROM users
                    WHERE username = %s AND role = 'admin'
                    LIMIT 1
                    """,
                    (identifier,),
                )
                user = cursor.fetchone()

        if not user or not check_password_hash(user["password_hash"], password):
            record_failed_login(conn, norm_identifier, ip_address)
            flash("Invalid credentials. Check your email/username and password.", "error")
            return render_template("auth/login.html", identifier=identifier), 401

        if user["is_blocked"]:
            flash("Your account has been blocked by an administrator.", "error")
            return render_template("auth/login.html", identifier=identifier), 403

        clear_login_attempts(conn, norm_identifier, ip_address)
        session.clear()
        session["user_id"] = user["id"]
        session["csrf_token"] = secrets.token_urlsafe(32)
        session.permanent = True

        flash(f"Welcome back, {user['name']}!", "success")
        return redirect(url_for(dashboard_endpoint_for_role(user["role"])))

    return render_template("auth/login.html", identifier="")


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if g.get("current_user"):
        return redirect(url_for(dashboard_endpoint_for_role(g.current_user["role"])))

    form_data = {
        "role": "user",
        "name": "",
        "production_name": "",
        "email": "",
    }

    if request.method == "POST":
        role = (request.form.get("role") or "").strip().lower()
        form_data = {
            "role": role if role in ("user", "vendor") else "user",
            "name": (request.form.get("name") or "").strip(),
            "production_name": (request.form.get("production_name") or "").strip(),
            "email": (request.form.get("email") or "").strip().lower(),
        }

        if role not in ("user", "vendor"):
            flash("Please choose a valid account role (User or Vendor).", "error")
            return render_template("auth/register.html", form_data=form_data), 400

        errors = []
        name, err = validate_name(form_data["name"])
        if err:
            errors.append(err)

        production_name = None
        if role == "vendor":
            production_name, err = validate_production_name(form_data["production_name"])
            if err:
                errors.append(err)

        email, err = validate_email(form_data["email"])
        if err:
            errors.append(err)

        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""
        err = validate_password(password, confirm_password)
        if err:
            errors.append(err)

        if errors:
            for message in errors:
                flash(message, "error")
            return render_template("auth/register.html", form_data=form_data), 400

        conn = get_db()
        with conn.cursor() as cursor:
            cursor.execute("SELECT id FROM users WHERE email = %s LIMIT 1", (email,))
            if cursor.fetchone():
                flash("An account with this email address already exists.", "error")
                return render_template("auth/register.html", form_data=form_data), 409

            password_hash = generate_password_hash(password)
            try:
                cursor.execute(
                    """
                    INSERT INTO users (role, name, production_name, email, password_hash)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (role, name, production_name, email, password_hash),
                )
            except pymysql.err.IntegrityError:
                conn.rollback()
                flash("An account with this email address already exists.", "error")
                return render_template("auth/register.html", form_data=form_data), 409

        conn.commit()
        flash("Registration successful! Please log in with your email and password.", "success")
        return redirect(url_for("auth.login"))

    return render_template("auth/register.html", form_data=form_data)


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if g.get("current_user"):
        return redirect(url_for(dashboard_endpoint_for_role(g.current_user["role"])))

    if request.args.get("change") == "1":
        session.pop("reset_user_id", None)
        session.pop("reset_email", None)
        return redirect(url_for("auth.forgot_password"))

    reset_user_id = session.get("reset_user_id")
    reset_email = session.get("reset_email", "")

    if request.method == "POST":
        action = (request.form.get("step_action") or "verify_email").strip()
        conn = get_db()
        ip_address = get_client_ip()

        if action == "verify_email":
            email_input = (request.form.get("email") or "").strip().lower()
            email, err = validate_email(email_input)
            if err:
                flash(err, "error")
                return render_template("auth/forgot_password.html", step="email", email=email_input), 400

            rate_key = f"forgot:{email}"
            allowed, retry_minutes = check_login_rate_limit(conn, rate_key, ip_address)
            if not allowed:
                flash(f"Too many attempts. Please wait {retry_minutes} minute(s) before trying again.", "error")
                return render_template("auth/forgot_password.html", step="email", email=email_input), 429

            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT id, email, is_blocked
                    FROM users
                    WHERE email = %s AND role IN ('user', 'vendor')
                    LIMIT 1
                    """,
                    (email,),
                )
                account = cursor.fetchone()

            if not account:
                record_failed_login(conn, rate_key, ip_address)
                flash("No User or Vendor account found with that email address.", "error")
                return render_template("auth/forgot_password.html", step="email", email=email_input), 404

            if account["is_blocked"]:
                flash("Your account has been blocked by an administrator.", "error")
                return render_template("auth/forgot_password.html", step="email", email=email_input), 403

            clear_login_attempts(conn, rate_key, ip_address)
            session["reset_user_id"] = account["id"]
            session["reset_email"] = account["email"]
            flash("Email verified. Enter your new password below.", "success")
            return render_template("auth/forgot_password.html", step="reset", email=account["email"])

        if action == "reset_password":
            if not reset_user_id:
                flash("Please verify your email address first.", "warning")
                return redirect(url_for("auth.forgot_password"))

            new_password = request.form.get("new_password") or ""
            confirm_password = request.form.get("confirm_password") or ""
            err = validate_password(new_password, confirm_password)
            if err:
                flash(err, "error")
                return render_template("auth/forgot_password.html", step="reset", email=reset_email), 400

            new_hash = generate_password_hash(new_password)
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE users
                    SET password_hash = %s
                    WHERE id = %s AND role IN ('user', 'vendor') AND is_blocked = 0
                    """,
                    (new_hash, reset_user_id),
                )
                updated = cursor.rowcount
            conn.commit()

            session.pop("reset_user_id", None)
            session.pop("reset_email", None)

            if not updated:
                flash("Unable to reset password for this account.", "error")
                return redirect(url_for("auth.forgot_password"))

            flash("Password updated! Please sign in with your new password.", "success")
            return redirect(url_for("auth.login"))

    step = "reset" if reset_user_id else "email"
    return render_template("auth/forgot_password.html", step=step, email=reset_email)


@auth_bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have been logged out securely.", "success")
    return redirect(url_for("auth.login"))
