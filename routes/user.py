from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from db import get_db, sync_released_products
from routes.profile_helper import handle_profile_page
from security import role_required
from validators import validate_feedback, validate_github_url

user_bp = Blueprint("user", __name__, url_prefix="/user")


@user_bp.route("/dashboard")
@role_required("user")
def dashboard():
    conn = get_db()
    sync_released_products(conn)
    user_id = g.current_user["id"]
    query = (request.args.get("q") or "").strip()

    with conn.cursor() as cursor:
        if query:
            like = f"%{query}%"
            cursor.execute(
                """
                SELECT p.id, p.name, p.image_filename, p.file_size, p.status, p.release_date, p.created_at,
                       u.production_name
                FROM products p
                INNER JOIN users u ON u.id = p.vendor_id
                INNER JOIN early_access_grants eag ON eag.product_id = p.id AND eag.user_id = %s
                WHERE p.status = 'early_access'
                  AND (p.name LIKE %s OR u.production_name LIKE %s)
                ORDER BY p.created_at DESC
                """,
                (user_id, like, like),
            )
            early_access_products = cursor.fetchall()

            cursor.execute(
                """
                SELECT p.id, p.name, p.image_filename, p.file_size, p.status, p.release_date, p.created_at,
                       u.production_name
                FROM products p
                INNER JOIN users u ON u.id = p.vendor_id
                WHERE p.status = 'public'
                  AND (p.name LIKE %s OR u.production_name LIKE %s)
                ORDER BY p.created_at DESC
                """,
                (like, like),
            )
            public_products = cursor.fetchall()
        else:
            cursor.execute(
                """
                SELECT p.id, p.name, p.image_filename, p.file_size, p.status, p.release_date, p.created_at,
                       u.production_name
                FROM products p
                INNER JOIN users u ON u.id = p.vendor_id
                INNER JOIN early_access_grants eag ON eag.product_id = p.id AND eag.user_id = %s
                WHERE p.status = 'early_access'
                ORDER BY p.created_at DESC
                """,
                (user_id,),
            )
            early_access_products = cursor.fetchall()

            cursor.execute(
                """
                SELECT p.id, p.name, p.image_filename, p.file_size, p.status, p.release_date, p.created_at,
                       u.production_name
                FROM products p
                INNER JOIN users u ON u.id = p.vendor_id
                WHERE p.status = 'public'
                ORDER BY p.created_at DESC
                """
            )
            public_products = cursor.fetchall()

    return render_template(
        "user/dashboard.html",
        early_access_products=early_access_products,
        public_products=public_products,
        search_query=query,
    )


@user_bp.route("/download/<int:product_id>")
@role_required("user")
def download_product(product_id: int):
    conn = get_db()
    sync_released_products(conn)
    user_id = g.current_user["id"]

    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT p.id, p.name, p.github_url, p.status,
                   EXISTS(
                       SELECT 1 FROM early_access_grants eag
                       WHERE eag.product_id = p.id AND eag.user_id = %s
                   ) AS has_grant
            FROM products p
            WHERE p.id = %s
            LIMIT 1
            """,
            (user_id, product_id),
        )
        product = cursor.fetchone()

    if not product:
        abort(404, description="Product not found.")

    if product["status"] != "public" and not product["has_grant"]:
        abort(403, description="You do not have permission to download this Early Access product.")

    valid_url, err = validate_github_url(product["github_url"])
    if err or not valid_url:
        abort(400, description="This product's download link is invalid.")

    return redirect(valid_url, code=302)


@user_bp.route("/feedback", methods=["GET", "POST"])
@role_required("user")
def feedback():
    conn = get_db()
    sync_released_products(conn)
    user_id = g.current_user["id"]
    form_data = {"recipient_choice": "admin", "subject": "", "message": ""}

    with conn.cursor() as cursor:
        # Only list products this user is permitted to access so ungranted products stay hidden.
        cursor.execute(
            """
            SELECT p.id, p.name, p.vendor_id, u.production_name
            FROM products p
            INNER JOIN users u ON u.id = p.vendor_id
            LEFT JOIN early_access_grants eag ON eag.product_id = p.id AND eag.user_id = %s
            WHERE p.status = 'public' OR eag.id IS NOT NULL
            ORDER BY p.name ASC
            """,
            (user_id,),
        )
        accessible_products = cursor.fetchall()

    if request.method == "POST":
        recipient_choice = (request.form.get("recipient_choice") or "admin").strip()
        form_data = {
            "recipient_choice": recipient_choice,
            "subject": (request.form.get("subject") or "").strip(),
            "message": (request.form.get("message") or "").strip(),
        }

        subject, message, err = validate_feedback(form_data["subject"], form_data["message"])
        if err:
            flash(err, "error")
        elif recipient_choice == "admin":
            with conn.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO feedback (sender_id, recipient_role, recipient_id, product_id, subject, message)
                    VALUES (%s, 'admin', NULL, NULL, %s, %s)
                    """,
                    (user_id, subject, message),
                )
            conn.commit()
            flash("Feedback sent to Admin.", "success")
            return redirect(url_for("user.feedback"))
        elif recipient_choice.startswith("product:"):
            try:
                product_id = int(recipient_choice.split(":", 1)[1])
            except ValueError:
                product_id = 0

            matched = next((p for p in accessible_products if p["id"] == product_id), None)
            if not matched:
                flash("Please choose Admin or a valid product vendor you have access to.", "error")
            else:
                with conn.cursor() as cursor:
                    cursor.execute(
                        """
                        INSERT INTO feedback (sender_id, recipient_role, recipient_id, product_id, subject, message)
                        VALUES (%s, 'vendor', %s, %s, %s, %s)
                        """,
                        (user_id, matched["vendor_id"], matched["id"], subject, message),
                    )
                conn.commit()
                flash(f"Feedback sent to {matched['production_name']}.", "success")
                return redirect(url_for("user.feedback"))
        else:
            flash("Please choose a valid feedback recipient.", "error")

    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT f.id, f.recipient_role, f.subject, f.message, f.admin_reply, f.replied_at, f.created_at,
                   v.production_name AS vendor_production, p.name AS product_name
            FROM feedback f
            LEFT JOIN users v ON v.id = f.recipient_id
            LEFT JOIN products p ON p.id = f.product_id
            WHERE f.sender_id = %s
            ORDER BY f.created_at DESC
            """,
            (user_id,),
        )
        sent_feedback = cursor.fetchall()

    return render_template(
        "user/feedback.html",
        accessible_products=accessible_products,
        sent_feedback=sent_feedback,
        form_data=form_data,
    )


@user_bp.route("/profile", methods=["GET", "POST"])
@role_required("user")
def profile():
    return handle_profile_page("user")
