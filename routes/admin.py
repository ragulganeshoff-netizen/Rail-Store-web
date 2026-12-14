from datetime import date
from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for
from werkzeug.security import check_password_hash, generate_password_hash
import pymysql

from db import get_db, sync_released_products
from security import delete_uploaded_image, process_product_gallery_uploads, role_required, save_uploaded_image
from validators import (
    validate_email,
    validate_file_size,
    validate_github_url,
    validate_name,
    validate_password,
    validate_product_name,
    validate_product_status,
    validate_production_name,
    validate_release_date,
)

admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.route("/dashboard")
@role_required("admin")
def dashboard():
    conn = get_db()
    sync_released_products(conn)

    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT
                (SELECT COUNT(*) FROM users WHERE role = 'user') AS total_users,
                (SELECT COUNT(*) FROM users WHERE role = 'vendor') AS total_vendors,
                (SELECT COUNT(*) FROM products) AS total_products,
                (SELECT COUNT(*) FROM feedback) AS total_feedback,
                (SELECT COUNT(*) FROM products WHERE status = 'early_access') AS early_access_products,
                (SELECT COUNT(*) FROM users WHERE role IN ('user', 'vendor') AND is_blocked = 1) AS blocked_accounts,
                (SELECT COUNT(*) FROM feedback WHERE admin_reply IS NULL) AS pending_feedback
            """
        )
        totals = cursor.fetchone() or {}

        cursor.execute(
            """
            SELECT p.id, p.name, p.status, p.release_date, p.created_at, u.production_name
            FROM products p
            INNER JOIN users u ON u.id = p.vendor_id
            ORDER BY p.created_at DESC
            LIMIT 5
            """
        )
        recent_products = cursor.fetchall()

        cursor.execute(
            """
            SELECT f.id, f.subject, f.recipient_role, f.admin_reply, f.created_at,
                   s.name AS sender_name, s.role AS sender_role
            FROM feedback f
            INNER JOIN users s ON s.id = f.sender_id
            ORDER BY f.created_at DESC
            LIMIT 5
            """
        )
        recent_feedback = cursor.fetchall()

    return render_template(
        "admin/dashboard.html",
        totals=totals,
        recent_products=recent_products,
        recent_feedback=recent_feedback,
    )


@admin_bp.route("/users")
@role_required("admin")
def users():
    conn = get_db()
    role_filter = (request.args.get("role") or "all").strip().lower()
    query = (request.args.get("q") or "").strip()

    sql = """
        SELECT id, role, name, production_name, email, is_blocked, created_at
        FROM users
        WHERE role IN ('user', 'vendor')
    """
    params = []

    if role_filter in ("user", "vendor"):
        sql += " AND role = %s"
        params.append(role_filter)

    if query:
        like = f"%{query}%"
        sql += " AND (name LIKE %s OR email LIKE %s OR production_name LIKE %s)"
        params.extend([like, like, like])

    sql += " ORDER BY created_at DESC"

    with conn.cursor() as cursor:
        cursor.execute(sql, tuple(params))
        accounts = cursor.fetchall()

    return render_template(
        "admin/users.html",
        accounts=accounts,
        role_filter=role_filter,
        search_query=query,
    )


@admin_bp.route("/users/<int:target_id>/edit", methods=["POST"])
@role_required("admin")
def edit_user(target_id: int):
    conn = get_db()
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT id, role FROM users WHERE id = %s AND role IN ('user', 'vendor') LIMIT 1",
            (target_id,),
        )
        target = cursor.fetchone()

    if not target:
        abort(404, description="User or vendor account not found.")

    errors = []
    name, err = validate_name(request.form.get("name"))
    if err:
        errors.append(err)

    production_name = None
    if target["role"] == "vendor":
        production_name, err = validate_production_name(request.form.get("production_name"))
        if err:
            errors.append(err)

    email, err = validate_email(request.form.get("email"))
    if err:
        errors.append(err)

    if errors:
        for msg in errors:
            flash(msg, "error")
        return redirect(url_for("admin.users"))

    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT id FROM users WHERE email = %s AND id != %s LIMIT 1",
            (email, target_id),
        )
        if cursor.fetchone():
            flash("Another account already uses this email address.", "error")
            return redirect(url_for("admin.users"))

        cursor.execute(
            """
            UPDATE users
            SET name = %s, production_name = %s, email = %s
            WHERE id = %s AND role IN ('user', 'vendor')
            """,
            (name, production_name, email, target_id),
        )
    conn.commit()
    flash("Account details updated.", "success")
    return redirect(url_for("admin.users"))


@admin_bp.route("/users/<int:target_id>/toggle-block", methods=["POST"])
@role_required("admin")
def toggle_block_user(target_id: int):
    conn = get_db()
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT id, name, is_blocked FROM users WHERE id = %s AND role IN ('user', 'vendor') LIMIT 1",
            (target_id,),
        )
        target = cursor.fetchone()
        if not target:
            abort(404, description="Account not found.")

        new_state = 0 if target["is_blocked"] else 1
        cursor.execute(
            "UPDATE users SET is_blocked = %s WHERE id = %s",
            (new_state, target_id),
        )
    conn.commit()
    action_word = "blocked" if new_state else "unblocked"
    flash(f"{target['name']} has been {action_word}.", "success")
    return redirect(url_for("admin.users"))


@admin_bp.route("/users/<int:target_id>/delete", methods=["POST"])
@role_required("admin")
def delete_user(target_id: int):
    conn = get_db()
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT id, role, name FROM users WHERE id = %s AND role IN ('user', 'vendor') LIMIT 1",
            (target_id,),
        )
        target = cursor.fetchone()
        if not target:
            abort(404, description="Account not found.")

        product_images = []
        if target["role"] == "vendor":
            cursor.execute("SELECT image_filename FROM products WHERE vendor_id = %s", (target_id,))
            product_images = [row["image_filename"] for row in cursor.fetchall()]
            cursor.execute(
                """
                SELECT pi.image_filename
                FROM product_images pi
                INNER JOIN products p ON p.id = pi.product_id
                WHERE p.vendor_id = %s
                """,
                (target_id,),
            )
            product_images.extend(row["image_filename"] for row in cursor.fetchall())

        cursor.execute("DELETE FROM users WHERE id = %s", (target_id,))
    conn.commit()

    for img_name in product_images:
        delete_uploaded_image(img_name, current_app.config["UPLOAD_FOLDER"])

    flash(f"Deleted {target['role']} account '{target['name']}'.", "success")
    return redirect(url_for("admin.users"))


@admin_bp.route("/products")
@role_required("admin")
def products():
    conn = get_db()
    sync_released_products(conn)
    query = (request.args.get("q") or "").strip()

    with conn.cursor() as cursor:
        if query:
            like = f"%{query}%"
            cursor.execute(
                """
                SELECT p.*, u.name AS vendor_name, u.production_name, COUNT(eag.id) AS grant_count
                FROM products p
                INNER JOIN users u ON u.id = p.vendor_id
                LEFT JOIN early_access_grants eag ON eag.product_id = p.id
                WHERE p.name LIKE %s OR u.production_name LIKE %s OR u.name LIKE %s
                GROUP BY p.id
                ORDER BY p.created_at DESC
                """,
                (like, like, like),
            )
        else:
            cursor.execute(
                """
                SELECT p.*, u.name AS vendor_name, u.production_name, COUNT(eag.id) AS grant_count
                FROM products p
                INNER JOIN users u ON u.id = p.vendor_id
                LEFT JOIN early_access_grants eag ON eag.product_id = p.id
                GROUP BY p.id
                ORDER BY p.created_at DESC
                """
            )
        all_products = cursor.fetchall()

    return render_template("admin/products.html", products=all_products, search_query=query)


@admin_bp.route("/products/<int:product_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def edit_product(product_id: int):
    conn = get_db()
    sync_released_products(conn)

    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT p.*, u.production_name, u.name AS vendor_name
            FROM products p
            INNER JOIN users u ON u.id = p.vendor_id
            WHERE p.id = %s
            LIMIT 1
            """,
            (product_id,),
        )
        product = cursor.fetchone()

    if not product:
        abort(404, description="Product not found.")

    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT sort_order, image_filename FROM product_images WHERE product_id = %s ORDER BY sort_order ASC",
            (product_id,),
        )
        gallery_map = {row["sort_order"]: row["image_filename"] for row in cursor.fetchall()}

    form_data = {
        "name": product["name"],
        "file_size": product["file_size"],
        "github_url": product["github_url"],
        "status": product["status"],
        "release_date": product["release_date"].strftime("%Y-%m-%d") if product["release_date"] else "",
    }

    if request.method == "POST":
        form_data = {
            "name": (request.form.get("name") or "").strip(),
            "file_size": (request.form.get("file_size") or "").strip(),
            "github_url": (request.form.get("github_url") or "").strip(),
            "status": (request.form.get("status") or "public").strip().lower(),
            "release_date": (request.form.get("release_date") or "").strip(),
        }

        errors = []
        name, err = validate_product_name(form_data["name"])
        if err:
            errors.append(err)

        file_size, err = validate_file_size(form_data["file_size"])
        if err:
            errors.append(err)

        github_url, err = validate_github_url(form_data["github_url"])
        if err:
            errors.append(err)

        status, err = validate_product_status(form_data["status"])
        if err:
            errors.append(err)

        release_date = None
        if status:
            release_date, err = validate_release_date(form_data["release_date"], status)
            if err:
                errors.append(err)

        new_image = request.files.get("image")
        new_filename = None
        if new_image and new_image.filename:
            new_filename, img_err = save_uploaded_image(new_image, current_app.config["UPLOAD_FOLDER"])
            if img_err:
                errors.append(img_err)

        gallery_updates, gallery_errors = process_product_gallery_uploads(
            request.files,
            current_app.config["UPLOAD_FOLDER"],
            require_all=False,
        )
        if gallery_errors:
            errors.extend(gallery_errors)

        if errors:
            if new_filename:
                delete_uploaded_image(new_filename, current_app.config["UPLOAD_FOLDER"])
            for fn in gallery_updates.values():
                delete_uploaded_image(fn, current_app.config["UPLOAD_FOLDER"])
            for msg in errors:
                flash(msg, "error")
            return render_template("admin/product_edit.html", product=product, form_data=form_data, gallery_map=gallery_map), 400

        auto_released = status == "early_access" and release_date is not None and release_date <= date.today()
        final_status = "public" if auto_released else status
        final_image = new_filename if new_filename else product["image_filename"]

        replaced_gallery_files = []
        with conn.cursor() as cursor:
            cursor.execute(
                """
                UPDATE products
                SET name = %s, image_filename = %s, file_size = %s, github_url = %s, status = %s, release_date = %s
                WHERE id = %s
                """,
                (name, final_image, file_size, github_url, final_status, release_date, product_id),
            )
            for slot, fn in gallery_updates.items():
                if slot in gallery_map:
                    replaced_gallery_files.append(gallery_map[slot])
                    cursor.execute(
                        "UPDATE product_images SET image_filename = %s WHERE product_id = %s AND sort_order = %s",
                        (fn, product_id, slot),
                    )
                else:
                    cursor.execute(
                        "INSERT INTO product_images (product_id, image_filename, sort_order) VALUES (%s, %s, %s)",
                        (product_id, fn, slot),
                    )
        conn.commit()

        if new_filename and product["image_filename"] != new_filename:
            delete_uploaded_image(product["image_filename"], current_app.config["UPLOAD_FOLDER"])
        for old_fn in replaced_gallery_files:
            delete_uploaded_image(old_fn, current_app.config["UPLOAD_FOLDER"])

        flash("Product updated by Admin.", "success")
        return redirect(url_for("admin.products"))

    return render_template("admin/product_edit.html", product=product, form_data=form_data, gallery_map=gallery_map)


@admin_bp.route("/products/<int:product_id>/delete", methods=["POST"])
@role_required("admin")
def delete_product(product_id: int):
    conn = get_db()
    with conn.cursor() as cursor:
        cursor.execute("SELECT id, name, image_filename FROM products WHERE id = %s LIMIT 1", (product_id,))
        product = cursor.fetchone()
        if not product:
            abort(404, description="Product not found.")
        cursor.execute("SELECT image_filename FROM product_images WHERE product_id = %s", (product_id,))
        gallery_filenames = [row["image_filename"] for row in cursor.fetchall()]
        cursor.execute("DELETE FROM products WHERE id = %s", (product_id,))
    conn.commit()

    delete_uploaded_image(product["image_filename"], current_app.config["UPLOAD_FOLDER"])
    for fn in gallery_filenames:
        delete_uploaded_image(fn, current_app.config["UPLOAD_FOLDER"])
    flash(f"Deleted product '{product['name']}'.", "success")
    return redirect(url_for("admin.products"))


@admin_bp.route("/early-access", methods=["GET", "POST"])
@role_required("admin")
def early_access():
    conn = get_db()
    sync_released_products(conn)

    if request.method == "POST":
        action = (request.form.get("action") or "").strip().lower()
        try:
            product_id = int(request.form.get("product_id") or 0)
            user_id = int(request.form.get("user_id") or 0)
        except ValueError:
            flash("Invalid product or user selection.", "error")
            return redirect(url_for("admin.early_access"))

        with conn.cursor() as cursor:
            cursor.execute("SELECT id, name, status FROM products WHERE id = %s LIMIT 1", (product_id,))
            product = cursor.fetchone()
            cursor.execute("SELECT id, name FROM users WHERE id = %s AND role = 'user' LIMIT 1", (user_id,))
            target_user = cursor.fetchone()

        if not product or not target_user:
            flash("Selected product or user does not exist.", "error")
            return redirect(url_for("admin.early_access"))

        if action == "grant":
            if product["status"] != "early_access":
                flash("Only Early Access products require access grants (Public products are open to all).", "warning")
                return redirect(url_for("admin.early_access", product_id=product_id))
            try:
                with conn.cursor() as cursor:
                    cursor.execute(
                        """
                        INSERT INTO early_access_grants (product_id, user_id, granted_by)
                        VALUES (%s, %s, %s)
                        """,
                        (product_id, user_id, g.current_user["id"]),
                    )
                conn.commit()
                flash(f"Granted early access for '{product['name']}' to {target_user['name']}.", "success")
            except pymysql.err.IntegrityError:
                conn.rollback()
                flash(f"{target_user['name']} already has early access to '{product['name']}'.", "warning")
        elif action == "revoke":
            with conn.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM early_access_grants WHERE product_id = %s AND user_id = %s",
                    (product_id, user_id),
                )
            conn.commit()
            flash(f"Removed early access for '{product['name']}' from {target_user['name']}.", "success")
        else:
            flash("Unsupported action.", "error")

        return redirect(url_for("admin.early_access", product_id=product_id))

    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT p.id, p.name, p.status, p.release_date, u.production_name
            FROM products p
            INNER JOIN users u ON u.id = p.vendor_id
            WHERE p.status = 'early_access'
            ORDER BY p.created_at DESC
            """
        )
        early_products = cursor.fetchall()

        selected_product_id = request.args.get("product_id", type=int)
        if not selected_product_id and early_products:
            selected_product_id = early_products[0]["id"]

        cursor.execute(
            """
            SELECT eag.product_id, eag.user_id, eag.created_at,
                   p.name AS product_name, u.name AS user_name, u.email AS user_email
            FROM early_access_grants eag
            INNER JOIN products p ON p.id = eag.product_id
            INNER JOIN users u ON u.id = eag.user_id
            ORDER BY eag.created_at DESC
            """
        )
        all_grants = cursor.fetchall()

        cursor.execute(
            """
            SELECT id, name, email, is_blocked
            FROM users
            WHERE role = 'user'
            ORDER BY name ASC
            LIMIT 100
            """
        )
        user_choices = cursor.fetchall()

    return render_template(
        "admin/early_access.html",
        early_products=early_products,
        selected_product_id=selected_product_id,
        all_grants=all_grants,
        user_choices=user_choices,
    )


@admin_bp.route("/api/users")
@role_required("admin")
def search_users():
    query = (request.args.get("q") or "").strip()
    conn = get_db()
    with conn.cursor() as cursor:
        if query:
            like = f"%{query}%"
            cursor.execute(
                """
                SELECT id, name, email, is_blocked
                FROM users
                WHERE role = 'user' AND (name LIKE %s OR email LIKE %s)
                ORDER BY name ASC
                LIMIT 30
                """,
                (like, like),
            )
        else:
            cursor.execute(
                """
                SELECT id, name, email, is_blocked
                FROM users
                WHERE role = 'user'
                ORDER BY name ASC
                LIMIT 30
                """
            )
        rows = cursor.fetchall()
    return jsonify({"users": rows})


@admin_bp.route("/feedback")
@role_required("admin")
def feedback():
    conn = get_db()
    filter_mode = (request.args.get("filter") or "all").strip().lower()

    sql = """
        SELECT f.*,
               s.name AS sender_name, s.email AS sender_email, s.role AS sender_role,
               r.name AS recipient_name, r.production_name AS recipient_production,
               p.name AS product_name
        FROM feedback f
        INNER JOIN users s ON s.id = f.sender_id
        LEFT JOIN users r ON r.id = f.recipient_id
        LEFT JOIN products p ON p.id = f.product_id
    """
    if filter_mode == "unreplied":
        sql += " WHERE f.admin_reply IS NULL"
    sql += " ORDER BY f.created_at DESC"

    with conn.cursor() as cursor:
        cursor.execute(sql)
        items = cursor.fetchall()

    return render_template("admin/feedback.html", feedback_items=items, filter_mode=filter_mode)


@admin_bp.route("/feedback/<int:feedback_id>/reply", methods=["POST"])
@role_required("admin")
def reply_feedback(feedback_id: int):
    reply_text = (request.form.get("admin_reply") or "").strip()
    if len(reply_text) < 2 or len(reply_text) > 2000:
        flash("Reply must be between 2 and 2000 characters.", "error")
        return redirect(url_for("admin.feedback"))

    conn = get_db()
    with conn.cursor() as cursor:
        cursor.execute("SELECT id FROM feedback WHERE id = %s LIMIT 1", (feedback_id,))
        if not cursor.fetchone():
            abort(404, description="Feedback entry not found.")
        cursor.execute(
            """
            UPDATE feedback
            SET admin_reply = %s, replied_at = NOW()
            WHERE id = %s
            """,
            (reply_text, feedback_id),
        )
    conn.commit()
    flash("Reply saved.", "success")
    return redirect(url_for("admin.feedback"))


@admin_bp.route("/feedback/<int:feedback_id>/delete", methods=["POST"])
@role_required("admin")
def delete_feedback(feedback_id: int):
    conn = get_db()
    with conn.cursor() as cursor:
        cursor.execute("SELECT id FROM feedback WHERE id = %s LIMIT 1", (feedback_id,))
        if not cursor.fetchone():
            abort(404, description="Feedback entry not found.")
        cursor.execute("DELETE FROM feedback WHERE id = %s", (feedback_id,))
    conn.commit()
    flash("Feedback item deleted.", "success")
    return redirect(url_for("admin.feedback"))


@admin_bp.route("/settings", methods=["GET", "POST"])
@role_required("admin")
def settings():
    if request.method == "POST":
        current_password = request.form.get("current_password") or ""
        new_password = request.form.get("new_password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        conn = get_db()
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT id, password_hash FROM users WHERE id = %s AND role = 'admin' LIMIT 1",
                (g.current_user["id"],),
            )
            admin_row = cursor.fetchone()

        if not admin_row or not check_password_hash(admin_row["password_hash"], current_password):
            flash("Current password is incorrect.", "error")
            return render_template("admin/settings.html"), 400

        err = validate_password(new_password, confirm_password)
        if err:
            flash(err, "error")
            return render_template("admin/settings.html"), 400

        new_hash = generate_password_hash(new_password)
        with conn.cursor() as cursor:
            cursor.execute(
                "UPDATE users SET password_hash = %s WHERE id = %s AND role = 'admin'",
                (new_hash, admin_row["id"]),
            )
        conn.commit()

        flash("Admin password updated. This change persists across all future redeploys.", "success")
        return redirect(url_for("admin.settings"))

    return render_template("admin/settings.html")
