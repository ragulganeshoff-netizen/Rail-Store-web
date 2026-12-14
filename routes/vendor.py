from datetime import date
from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for
import pymysql

from db import get_db, sync_released_products
from routes.profile_helper import handle_profile_page
from security import delete_uploaded_image, process_product_gallery_uploads, role_required, save_uploaded_image
from validators import (
    validate_feedback,
    validate_file_size,
    validate_github_url,
    validate_product_name,
    validate_product_status,
    validate_release_date,
)

vendor_bp = Blueprint("vendor", __name__, url_prefix="/vendor")


def _get_owned_product_or_abort(conn, product_id: int, vendor_id: int):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT id, vendor_id, name, image_filename, file_size, github_url, status, release_date, created_at
            FROM products
            WHERE id = %s
            LIMIT 1
            """,
            (product_id,),
        )
        product = cursor.fetchone()
    if not product:
        abort(404, description="Product not found.")
    if product["vendor_id"] != vendor_id:
        abort(403, description="You can only manage your own products.")
    return product


@vendor_bp.route("/dashboard")
@role_required("vendor")
def dashboard():
    conn = get_db()
    sync_released_products(conn)
    vendor_id = g.current_user["id"]
    query = (request.args.get("q") or "").strip()

    with conn.cursor() as cursor:
        if query:
            like = f"%{query}%"
            cursor.execute(
                """
                SELECT p.*, COUNT(eag.id) AS grant_count
                FROM products p
                LEFT JOIN early_access_grants eag ON eag.product_id = p.id
                WHERE p.vendor_id = %s AND p.name LIKE %s
                GROUP BY p.id
                ORDER BY p.created_at DESC
                """,
                (vendor_id, like),
            )
        else:
            cursor.execute(
                """
                SELECT p.*, COUNT(eag.id) AS grant_count
                FROM products p
                LEFT JOIN early_access_grants eag ON eag.product_id = p.id
                WHERE p.vendor_id = %s
                GROUP BY p.id
                ORDER BY p.created_at DESC
                """,
                (vendor_id,),
            )
        products = cursor.fetchall()

        cursor.execute(
            """
            SELECT
                COUNT(*) AS total_products,
                SUM(CASE WHEN status = 'public' THEN 1 ELSE 0 END) AS public_count,
                SUM(CASE WHEN status = 'early_access' THEN 1 ELSE 0 END) AS early_count
            FROM products
            WHERE vendor_id = %s
            """,
            (vendor_id,),
        )
        stats = cursor.fetchone() or {}

    return render_template("vendor/dashboard.html", products=products, stats=stats, search_query=query)


@vendor_bp.route("/products/new", methods=["GET", "POST"])
@role_required("vendor")
def add_product():
    form_data = {
        "name": "",
        "file_size": "",
        "github_url": "",
        "status": "public",
        "release_date": "",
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

        image_file = request.files.get("image")
        if not image_file or not image_file.filename:
            errors.append("Please upload a product thumbnail image.")

        gallery_files, gallery_errors = process_product_gallery_uploads(
            request.files,
            current_app.config["UPLOAD_FOLDER"],
            require_all=True,
        )
        if gallery_errors:
            errors.extend(gallery_errors)

        if errors:
            for fn in gallery_files.values():
                delete_uploaded_image(fn, current_app.config["UPLOAD_FOLDER"])
            for msg in errors:
                flash(msg, "error")
            return render_template("vendor/product_form.html", mode="create", form_data=form_data, product=None, gallery_map={}), 400

        saved_filename, img_err = save_uploaded_image(image_file, current_app.config["UPLOAD_FOLDER"])
        if img_err:
            for fn in gallery_files.values():
                delete_uploaded_image(fn, current_app.config["UPLOAD_FOLDER"])
            flash(img_err, "error")
            return render_template("vendor/product_form.html", mode="create", form_data=form_data, product=None, gallery_map={}), 400

        auto_released = status == "early_access" and release_date is not None and release_date <= date.today()
        final_status = "public" if auto_released else status

        conn = get_db()
        try:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO products (vendor_id, name, image_filename, file_size, github_url, status, release_date)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    """,
                    (g.current_user["id"], name, saved_filename, file_size, github_url, final_status, release_date),
                )
                new_product_id = cursor.lastrowid
                for slot in range(1, 5):
                    cursor.execute(
                        """
                        INSERT INTO product_images (product_id, image_filename, sort_order)
                        VALUES (%s, %s, %s)
                        """,
                        (new_product_id, gallery_files[slot], slot),
                    )
            conn.commit()
        except Exception:
            conn.rollback()
            delete_uploaded_image(saved_filename, current_app.config["UPLOAD_FOLDER"])
            for fn in gallery_files.values():
                delete_uploaded_image(fn, current_app.config["UPLOAD_FOLDER"])
            raise

        if auto_released:
            flash("Product created! Because its release date is today, it is automatically Public.", "success")
        else:
            flash("Product added successfully.", "success")
        return redirect(url_for("vendor.dashboard"))

    return render_template("vendor/product_form.html", mode="create", form_data=form_data, product=None, gallery_map={})


@vendor_bp.route("/products/<int:product_id>/edit", methods=["GET", "POST"])
@role_required("vendor")
def edit_product(product_id: int):
    conn = get_db()
    sync_released_products(conn)
    product = _get_owned_product_or_abort(conn, product_id, g.current_user["id"])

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
            return render_template("vendor/product_form.html", mode="edit", form_data=form_data, product=product, gallery_map=gallery_map), 400

        auto_released = status == "early_access" and release_date is not None and release_date <= date.today()
        final_status = "public" if auto_released else status
        final_image = new_filename if new_filename else product["image_filename"]

        replaced_gallery_files = []
        with conn.cursor() as cursor:
            cursor.execute(
                """
                UPDATE products
                SET name = %s, image_filename = %s, file_size = %s, github_url = %s, status = %s, release_date = %s
                WHERE id = %s AND vendor_id = %s
                """,
                (name, final_image, file_size, github_url, final_status, release_date, product_id, g.current_user["id"]),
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

        if auto_released:
            flash("Product updated and automatically switched to Public on its release date.", "success")
        else:
            flash("Product updated successfully.", "success")
        return redirect(url_for("vendor.dashboard"))

    return render_template("vendor/product_form.html", mode="edit", form_data=form_data, product=product, gallery_map=gallery_map)


@vendor_bp.route("/products/<int:product_id>/delete", methods=["POST"])
@role_required("vendor")
def delete_product(product_id: int):
    conn = get_db()
    product = _get_owned_product_or_abort(conn, product_id, g.current_user["id"])

    with conn.cursor() as cursor:
        cursor.execute("SELECT image_filename FROM product_images WHERE product_id = %s", (product_id,))
        gallery_filenames = [row["image_filename"] for row in cursor.fetchall()]
        cursor.execute(
            "DELETE FROM products WHERE id = %s AND vendor_id = %s",
            (product_id, g.current_user["id"]),
        )
    conn.commit()

    delete_uploaded_image(product["image_filename"], current_app.config["UPLOAD_FOLDER"])
    for fn in gallery_filenames:
        delete_uploaded_image(fn, current_app.config["UPLOAD_FOLDER"])
    flash(f"Deleted product '{product['name']}'.", "success")
    return redirect(url_for("vendor.dashboard"))


@vendor_bp.route("/early-access", methods=["GET", "POST"])
@role_required("vendor")
def early_access():
    conn = get_db()
    sync_released_products(conn)
    vendor_id = g.current_user["id"]

    if request.method == "POST":
        action = (request.form.get("action") or "").strip().lower()
        try:
            product_id = int(request.form.get("product_id") or 0)
            user_id = int(request.form.get("user_id") or 0)
        except ValueError:
            flash("Invalid product or user selection.", "error")
            return redirect(url_for("vendor.early_access"))

        product = _get_owned_product_or_abort(conn, product_id, vendor_id)

        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT id, name FROM users WHERE id = %s AND role = 'user' AND is_blocked = 0 LIMIT 1",
                (user_id,),
            )
            target_user = cursor.fetchone()

        if not target_user:
            flash("Selected user account was not found or is currently blocked.", "error")
            return redirect(url_for("vendor.early_access", product_id=product_id))

        if action == "grant":
            if product["status"] != "early_access":
                flash("Early access grants can only be assigned to Early Access products.", "warning")
                return redirect(url_for("vendor.early_access", product_id=product_id))
            try:
                with conn.cursor() as cursor:
                    cursor.execute(
                        """
                        INSERT INTO early_access_grants (product_id, user_id, granted_by)
                        VALUES (%s, %s, %s)
                        """,
                        (product_id, user_id, vendor_id),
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

        return redirect(url_for("vendor.early_access", product_id=product_id))

    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT id, name, status, release_date
            FROM products
            WHERE vendor_id = %s AND status = 'early_access'
            ORDER BY created_at DESC
            """,
            (vendor_id,),
        )
        early_products = cursor.fetchall()

        selected_product_id = request.args.get("product_id", type=int)
        if not selected_product_id and early_products:
            selected_product_id = early_products[0]["id"]

        if selected_product_id and not any(p["id"] == selected_product_id for p in early_products):
            selected_product_id = early_products[0]["id"] if early_products else None

        grants = []
        if selected_product_id:
            # Expose ONLY id, name, email (never private details like phone or account status).
            cursor.execute(
                """
                SELECT u.id AS user_id, u.name, u.email, eag.created_at
                FROM early_access_grants eag
                INNER JOIN users u ON u.id = eag.user_id
                WHERE eag.product_id = %s AND u.role = 'user'
                ORDER BY eag.created_at DESC
                """,
                (selected_product_id,),
            )
            grants = cursor.fetchall()

        # Initial user suggestions (name & email only) for non-JS fallback and quick pick.
        cursor.execute(
            """
            SELECT id, name, email
            FROM users
            WHERE role = 'user' AND is_blocked = 0
            ORDER BY name ASC
            LIMIT 50
            """
        )
        user_choices = cursor.fetchall()

    return render_template(
        "vendor/early_access.html",
        early_products=early_products,
        selected_product_id=selected_product_id,
        grants=grants,
        user_choices=user_choices,
    )


@vendor_bp.route("/api/users")
@role_required("vendor")
def search_users_for_access():
    """Return ONLY id, name, and email of active users—no private details exposed."""
    query = (request.args.get("q") or "").strip()
    conn = get_db()
    with conn.cursor() as cursor:
        if query:
            like = f"%{query}%"
            cursor.execute(
                """
                SELECT id, name, email
                FROM users
                WHERE role = 'user' AND is_blocked = 0
                  AND (name LIKE %s OR email LIKE %s)
                ORDER BY name ASC
                LIMIT 25
                """,
                (like, like),
            )
        else:
            cursor.execute(
                """
                SELECT id, name, email
                FROM users
                WHERE role = 'user' AND is_blocked = 0
                ORDER BY name ASC
                LIMIT 25
                """
            )
        rows = cursor.fetchall()
    return jsonify({"users": rows})


@vendor_bp.route("/feedback", methods=["GET", "POST"])
@role_required("vendor")
def feedback():
    conn = get_db()
    vendor_id = g.current_user["id"]
    form_data = {"subject": "", "message": ""}

    if request.method == "POST":
        form_data = {
            "subject": (request.form.get("subject") or "").strip(),
            "message": (request.form.get("message") or "").strip(),
        }
        subject, message, err = validate_feedback(form_data["subject"], form_data["message"])
        if err:
            flash(err, "error")
        else:
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO feedback (sender_id, recipient_role, recipient_id, product_id, subject, message)
                    VALUES (%s, 'admin', NULL, NULL, %s, %s)
                    """,
                    (vendor_id, subject, message),
                )
            conn.commit()
            flash("Feedback sent to Admin.", "success")
            return redirect(url_for("vendor.feedback"))

    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT f.id, f.subject, f.message, f.admin_reply, f.replied_at, f.created_at,
                   u.name AS sender_name, p.name AS product_name
            FROM feedback f
            INNER JOIN users u ON u.id = f.sender_id
            LEFT JOIN products p ON p.id = f.product_id
            WHERE f.recipient_role = 'vendor' AND f.recipient_id = %s
            ORDER BY f.created_at DESC
            """,
            (vendor_id,),
        )
        received_feedback = cursor.fetchall()

        cursor.execute(
            """
            SELECT id, subject, message, admin_reply, replied_at, created_at
            FROM feedback
            WHERE sender_id = %s AND recipient_role = 'admin'
            ORDER BY created_at DESC
            """,
            (vendor_id,),
        )
        sent_to_admin = cursor.fetchall()

    return render_template(
        "vendor/feedback.html",
        received_feedback=received_feedback,
        sent_to_admin=sent_to_admin,
        form_data=form_data,
    )


@vendor_bp.route("/profile", methods=["GET", "POST"])
@role_required("vendor")
def profile():
    return handle_profile_page("vendor")
