from flask import flash, g, redirect, render_template, request, url_for
from werkzeug.security import check_password_hash, generate_password_hash
import pymysql

from db import get_db
from validators import validate_email, validate_name, validate_password, validate_production_name


def handle_profile_page(expected_role: str):
    """Shared profile update and password change logic for User and Vendor accounts."""
    user = g.current_user
    conn = get_db()
    redirect_endpoint = "vendor.profile" if expected_role == "vendor" else "user.profile"

    form_data = {
        "name": user["name"],
        "email": user["email"] or "",
        "production_name": user.get("production_name") or "",
    }

    if request.method == "POST":
        form_type = (request.form.get("form_type") or "details").strip().lower()

        if form_type == "details":
            form_data = {
                "name": (request.form.get("name") or "").strip(),
                "email": (request.form.get("email") or "").strip().lower(),
                "production_name": (request.form.get("production_name") or "").strip(),
            }

            errors = []
            name, err = validate_name(form_data["name"])
            if err:
                errors.append(err)

            email, err = validate_email(form_data["email"])
            if err:
                errors.append(err)

            production_name = user.get("production_name")
            if expected_role == "vendor":
                production_name, err = validate_production_name(form_data["production_name"])
                if err:
                    errors.append(err)

            if errors:
                for msg in errors:
                    flash(msg, "error")
                return render_template("profile.html", form_data=form_data), 400

            with conn.cursor() as cursor:
                cursor.execute(
                    "SELECT id FROM users WHERE email = %s AND id != %s LIMIT 1",
                    (email, user["id"]),
                )
                if cursor.fetchone():
                    flash("Another account already uses this email address.", "error")
                    return render_template("profile.html", form_data=form_data), 409

                try:
                    if expected_role == "vendor":
                        cursor.execute(
                            """
                            UPDATE users
                            SET name = %s, production_name = %s, email = %s
                            WHERE id = %s AND role = 'vendor'
                            """,
                            (name, production_name, email, user["id"]),
                        )
                    else:
                        cursor.execute(
                            """
                            UPDATE users
                            SET name = %s, email = %s
                            WHERE id = %s AND role = 'user'
                            """,
                            (name, email, user["id"]),
                        )
                except pymysql.err.IntegrityError:
                    conn.rollback()
                    flash("Another account already uses this email address.", "error")
                    return render_template("profile.html", form_data=form_data), 409

            conn.commit()
            flash("Profile details updated successfully.", "success")
            return redirect(url_for(redirect_endpoint))

        if form_type == "password":
            current_password = request.form.get("current_password") or ""
            new_password = request.form.get("new_password") or ""
            confirm_password = request.form.get("confirm_password") or ""

            with conn.cursor() as cursor:
                cursor.execute(
                    "SELECT password_hash FROM users WHERE id = %s AND role = %s LIMIT 1",
                    (user["id"], expected_role),
                )
                row = cursor.fetchone()

            if not row or not check_password_hash(row["password_hash"], current_password):
                flash("Current password is incorrect.", "error")
                return render_template("profile.html", form_data=form_data), 400

            err = validate_password(new_password, confirm_password)
            if err:
                flash(err, "error")
                return render_template("profile.html", form_data=form_data), 400

            new_hash = generate_password_hash(new_password)
            with conn.cursor() as cursor:
                cursor.execute(
                    "UPDATE users SET password_hash = %s WHERE id = %s AND role = %s",
                    (new_hash, user["id"], expected_role),
                )
            conn.commit()
            flash("Password updated successfully.", "success")
            return redirect(url_for(redirect_endpoint))

    return render_template("profile.html", form_data=form_data)
