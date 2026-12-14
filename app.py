import logging
import os
import secrets
from datetime import datetime

from flask import Flask, abort, flash, g, jsonify, redirect, render_template, request, send_from_directory, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

from config import Config
from db import close_db, create_connection, get_db, init_db, sync_released_products
from routes import admin_bp, auth_bp, user_bp, vendor_bp
from security import (
    SAFE_IMAGE_NAME_RE,
    dashboard_endpoint_for_role,
    generate_csrf_token,
    load_current_user,
    login_required,
    validate_csrf,
)
from validators import validate_feedback, validate_github_url

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def create_app() -> Flask:
    app = Flask(__name__)
    app.config.from_object(Config)

    if not app.config["SECRET_KEY"]:
        if app.config["IS_PRODUCTION"]:
            logger.warning("SECRET_KEY is not set in production! Set SECRET_KEY in Railway variables.")
        else:
            logger.info("SECRET_KEY not set; generated temporary local session key.")
        app.config["SECRET_KEY"] = secrets.token_hex(32)

    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    app.register_blueprint(auth_bp)
    app.register_blueprint(vendor_bp)
    app.register_blueprint(user_bp)
    app.register_blueprint(admin_bp)

    app.teardown_appcontext(close_db)

    with app.app_context():
        init_db(app)

    @app.before_request
    def _security_hooks():
        if request.endpoint == "static":
            return
        validate_csrf()
        if request.endpoint != "health":
            load_current_user()

    @app.after_request
    def _security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        if request.endpoint != "static":
            response.headers.setdefault("Cache-Control", "no-store")
        return response

    @app.context_processor
    def _inject_template_globals():
        user = g.get("current_user")
        return {
            "csrf_token": generate_csrf_token,
            "current_user": user,
            "dashboard_endpoint": dashboard_endpoint_for_role(user["role"]) if user else "auth.login",
            "current_year": datetime.now().year,
        }

    @app.route("/")
    def index():
        conn = get_db()
        sync_released_products(conn)
        user = g.get("current_user")
        query = (request.args.get("q") or "").strip()

        with conn.cursor() as cursor:
            params = []
            where_clauses = []
            if user and user["role"] == "admin":
                where_clauses.append("1=1")
            elif user and user["role"] == "vendor":
                where_clauses.append("(p.status = 'public' OR p.vendor_id = %s)")
                params.append(user["id"])
            elif user and user["role"] == "user":
                where_clauses.append(
                    """
                    (p.status = 'public' OR EXISTS (
                        SELECT 1 FROM early_access_grants eag
                        WHERE eag.product_id = p.id AND eag.user_id = %s
                    ))
                    """
                )
                params.append(user["id"])
            else:
                where_clauses.append("p.status = 'public'")

            if query:
                like = f"%{query}%"
                where_clauses.append("(p.name LIKE %s OR u.production_name LIKE %s)")
                params.extend([like, like])

            sql = f"""
                SELECT p.id, p.name, p.image_filename, p.file_size, p.status, p.release_date, p.created_at,
                       u.production_name
                FROM products p
                INNER JOIN users u ON u.id = p.vendor_id
                WHERE {' AND '.join(where_clauses)}
                ORDER BY p.created_at DESC
            """
            cursor.execute(sql, tuple(params))
            products = cursor.fetchall()

        return render_template("index.html", products=products, search_query=query)

    @app.route("/product/<int:product_id>", methods=["GET", "POST"])
    def product_detail(product_id: int):
        conn = get_db()
        sync_released_products(conn)
        user = g.get("current_user")

        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT p.id, p.vendor_id, p.name, p.image_filename, p.file_size, p.status, p.release_date, p.created_at,
                       u.name AS vendor_name, u.production_name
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

            has_grant = False
            if user and user["role"] == "user":
                cursor.execute(
                    "SELECT 1 FROM early_access_grants WHERE product_id = %s AND user_id = %s LIMIT 1",
                    (product_id, user["id"]),
                )
                has_grant = bool(cursor.fetchone())

            can_view = (
                product["status"] == "public"
                or (
                    user is not None
                    and (
                        user["role"] == "admin"
                        or (user["role"] == "vendor" and product["vendor_id"] == user["id"])
                        or (user["role"] == "user" and has_grant)
                    )
                )
            )
            if not can_view:
                if not user:
                    flash("Please log in to view this Early Access product.", "warning")
                    return redirect(url_for("auth.login"))
                abort(403, description="You do not have access to view this Early Access product.")

            cursor.execute(
                "SELECT sort_order, image_filename FROM product_images WHERE product_id = %s ORDER BY sort_order ASC",
                (product_id,),
            )
            gallery_images = cursor.fetchall()

            form_data = {"subject": "", "message": ""}
            if request.method == "POST":
                if not user:
                    flash("Please log in to send feedback to this product's vendor.", "warning")
                    return redirect(url_for("auth.login"))

                form_data = {
                    "subject": (request.form.get("subject") or "").strip(),
                    "message": (request.form.get("message") or "").strip(),
                }
                subject, message, err = validate_feedback(form_data["subject"], form_data["message"])
                if err:
                    flash(err, "error")
                else:
                    # Goes strictly to this product's vendor only.
                    cursor.execute(
                        """
                        INSERT INTO feedback (sender_id, recipient_role, recipient_id, product_id, subject, message)
                        VALUES (%s, 'vendor', %s, %s, %s, %s)
                        """,
                        (user["id"], product["vendor_id"], product["id"], subject, message),
                    )
                    conn.commit()
                    flash(f"Feedback sent to {product['production_name']}.", "success")
                    return redirect(url_for("product_detail", product_id=product_id))

            user_product_feedback = []
            if user:
                cursor.execute(
                    """
                    SELECT subject, message, admin_reply, created_at
                    FROM feedback
                    WHERE sender_id = %s AND recipient_role = 'vendor' AND recipient_id = %s AND product_id = %s
                    ORDER BY created_at DESC
                    """,
                    (user["id"], product["vendor_id"], product["id"]),
                )
                user_product_feedback = cursor.fetchall()

        can_download = bool(
            user
            and (
                user["role"] == "admin"
                or (user["role"] == "vendor" and product["vendor_id"] == user["id"])
                or (user["role"] == "user" and (product["status"] == "public" or has_grant))
            )
        )

        return render_template(
            "product_detail.html",
            product=product,
            gallery_images=gallery_images,
            can_download=can_download,
            form_data=form_data,
            user_product_feedback=user_product_feedback,
        )

    @app.route("/product/<int:product_id>/download")
    @login_required
    def product_download(product_id: int):
        conn = get_db()
        sync_released_products(conn)
        user = g.current_user

        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT p.id, p.vendor_id, p.github_url, p.status,
                       EXISTS(
                           SELECT 1 FROM early_access_grants eag
                           WHERE eag.product_id = p.id AND eag.user_id = %s
                       ) AS has_grant
                FROM products p
                WHERE p.id = %s
                LIMIT 1
                """,
                (user["id"], product_id),
            )
            product = cursor.fetchone()

        if not product:
            abort(404, description="Product not found.")

        permitted = (
            user["role"] == "admin"
            or (user["role"] == "vendor" and product["vendor_id"] == user["id"])
            or (user["role"] == "user" and (product["status"] == "public" or product["has_grant"]))
        )
        if not permitted:
            abort(403, description="You do not have permission to download this product.")

        valid_url, err = validate_github_url(product["github_url"])
        if err or not valid_url:
            abort(400, description="This product's download link is invalid.")

        return redirect(valid_url, code=302)

    @app.route("/uploads/<filename>")
    def uploaded_image(filename: str):
        if not SAFE_IMAGE_NAME_RE.match(filename):
            abort(404)

        user = g.get("current_user")
        conn = get_db()
        sync_released_products(conn)

        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT p.id, p.vendor_id, p.status
                FROM products p
                WHERE p.image_filename = %s
                UNION
                SELECT p.id, p.vendor_id, p.status
                FROM product_images pi
                INNER JOIN products p ON p.id = pi.product_id
                WHERE pi.image_filename = %s
                LIMIT 1
                """,
                (filename, filename),
            )
            product = cursor.fetchone()

            if not product:
                abort(404)

            if product["status"] != "public":
                if not user:
                    abort(403)
                if user["role"] == "vendor" and product["vendor_id"] != user["id"]:
                    abort(403)
                elif user["role"] == "user":
                    cursor.execute(
                        "SELECT 1 FROM early_access_grants WHERE product_id = %s AND user_id = %s LIMIT 1",
                        (product["id"], user["id"]),
                    )
                    if not cursor.fetchone():
                        abort(403)

        return send_from_directory(app.config["UPLOAD_FOLDER"], filename)

    @app.route("/health")
    def health():
        conn = None
        try:
            conn = create_connection(app)
            with conn.cursor() as cursor:
                cursor.execute("SELECT 1")
            return jsonify({"status": "ok", "database": "connected"}), 200
        except Exception as exc:
            logger.error("Healthcheck database failure: %s", exc)
            return jsonify({"status": "degraded", "database": "unavailable"}), 503
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    @app.errorhandler(403)
    def handle_403(error):
        return render_template("errors/error.html", code=403, title="Access Denied", message=error.description), 403

    @app.errorhandler(404)
    def handle_404(error):
        return render_template("errors/error.html", code=404, title="Page Not Found", message=error.description), 404

    @app.errorhandler(413)
    def handle_413(error):
        return (
            render_template(
                "errors/error.html",
                code=413,
                title="File Too Large",
                message="Uploaded image exceeds the 5 MB size limit.",
            ),
            413,
        )

    @app.errorhandler(500)
    def handle_500(error):
        logger.exception("Unhandled server error: %s", error)
        return (
            render_template(
                "errors/error.html",
                code=500,
                title="Server Error",
                message="Something went wrong on our end. Please try again shortly.",
            ),
            500,
        )

    return app


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=app.config["DEBUG"])
