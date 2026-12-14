import logging
import re
import time
from datetime import date
import pymysql
from pymysql.cursors import DictCursor
from flask import current_app, g
from werkzeug.security import generate_password_hash

logger = logging.getLogger(__name__)

SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS users (
        id INT AUTO_INCREMENT PRIMARY KEY,
        role ENUM('admin', 'vendor', 'user') NOT NULL,
        username VARCHAR(80) NULL UNIQUE,
        name VARCHAR(120) NOT NULL,
        production_name VARCHAR(150) NULL,
        email VARCHAR(190) NULL UNIQUE,
        password_hash VARCHAR(255) NOT NULL,
        is_blocked TINYINT(1) NOT NULL DEFAULT 0,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        INDEX idx_users_role (role),
        INDEX idx_users_blocked (is_blocked)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS products (
        id INT AUTO_INCREMENT PRIMARY KEY,
        vendor_id INT NOT NULL,
        name VARCHAR(160) NOT NULL,
        image_filename VARCHAR(255) NOT NULL,
        file_size VARCHAR(40) NOT NULL,
        github_url VARCHAR(500) NOT NULL,
        status ENUM('public', 'early_access') NOT NULL DEFAULT 'public',
        release_date DATE NULL,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
        CONSTRAINT fk_products_vendor FOREIGN KEY (vendor_id) REFERENCES users(id) ON DELETE CASCADE,
        INDEX idx_products_vendor (vendor_id),
        INDEX idx_products_status (status),
        INDEX idx_products_release_date (release_date)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS product_images (
        id INT AUTO_INCREMENT PRIMARY KEY,
        product_id INT NOT NULL,
        image_filename VARCHAR(255) NOT NULL,
        sort_order TINYINT NOT NULL,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT fk_product_images_product FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE,
        UNIQUE KEY uq_product_sort (product_id, sort_order),
        INDEX idx_product_images_product (product_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS early_access_grants (
        id INT AUTO_INCREMENT PRIMARY KEY,
        product_id INT NOT NULL,
        user_id INT NOT NULL,
        granted_by INT NULL,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT fk_grants_product FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE CASCADE,
        CONSTRAINT fk_grants_user FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
        CONSTRAINT fk_grants_actor FOREIGN KEY (granted_by) REFERENCES users(id) ON DELETE SET NULL,
        UNIQUE KEY uq_product_user (product_id, user_id),
        INDEX idx_grants_user (user_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS feedback (
        id INT AUTO_INCREMENT PRIMARY KEY,
        sender_id INT NOT NULL,
        recipient_role ENUM('admin', 'vendor') NOT NULL,
        recipient_id INT NULL,
        product_id INT NULL,
        subject VARCHAR(160) NOT NULL,
        message TEXT NOT NULL,
        admin_reply TEXT NULL,
        replied_at DATETIME NULL,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT fk_feedback_sender FOREIGN KEY (sender_id) REFERENCES users(id) ON DELETE CASCADE,
        CONSTRAINT fk_feedback_recipient FOREIGN KEY (recipient_id) REFERENCES users(id) ON DELETE CASCADE,
        CONSTRAINT fk_feedback_product FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE SET NULL,
        INDEX idx_feedback_recipient (recipient_role, recipient_id),
        INDEX idx_feedback_sender (sender_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS login_attempts (
        id INT AUTO_INCREMENT PRIMARY KEY,
        identifier VARCHAR(190) NOT NULL,
        ip_address VARCHAR(64) NOT NULL,
        failed_count INT NOT NULL DEFAULT 0,
        locked_until DATETIME NULL,
        last_attempt_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE KEY uq_identifier_ip (identifier, ip_address),
        INDEX idx_attempts_ip (ip_address)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
]


def create_connection(app=None):
    cfg = app.config if app is not None else current_app.config
    return pymysql.connect(
        host=cfg["MYSQL_HOST"],
        port=cfg["MYSQL_PORT"],
        user=cfg["MYSQL_USER"],
        password=cfg["MYSQL_PASSWORD"],
        database=cfg["MYSQL_DATABASE"],
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=False,
        connect_timeout=10,
        read_timeout=15,
        write_timeout=15,
    )


def get_db():
    if "db" not in g:
        g.db = create_connection()
    return g.db


def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        try:
            db.close()
        except Exception:
            pass


def _ensure_database_exists(app):
    cfg = app.config
    db_name = (cfg.get("MYSQL_DATABASE") or "").strip()
    if not re.match(r"^[A-Za-z0-9_]{1,64}$", db_name):
        raise ValueError(f"Invalid MySQL database name: {db_name!r}")

    admin_conn = pymysql.connect(
        host=cfg["MYSQL_HOST"],
        port=cfg["MYSQL_PORT"],
        user=cfg["MYSQL_USER"],
        password=cfg["MYSQL_PASSWORD"],
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=True,
        connect_timeout=10,
    )
    try:
        with admin_conn.cursor() as cursor:
            cursor.execute(
                f"CREATE DATABASE IF NOT EXISTS `{db_name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
    finally:
        admin_conn.close()


def init_db(app, retries: int = 3, delay_seconds: float = 2.0):
    """Create tables if missing and seed the initial admin once without overwriting changes."""
    last_error = None
    for attempt in range(1, retries + 1):
        conn = None
        try:
            try:
                conn = create_connection(app)
            except pymysql.err.OperationalError as op_err:
                if op_err.args and op_err.args[0] == 1049:
                    _ensure_database_exists(app)
                    conn = create_connection(app)
                else:
                    raise
            with conn.cursor() as cursor:
                for stmt in SCHEMA_STATEMENTS:
                    cursor.execute(stmt)

                # Seed initial admin only if no admin account exists yet.
                # Redeploys never overwrite an admin's updated password.
                cursor.execute("SELECT id FROM users WHERE role = 'admin' LIMIT 1")
                existing_admin = cursor.fetchone()
                if not existing_admin:
                    admin_username = app.config["ADMIN_USERNAME"]
                    admin_password = app.config["ADMIN_PASSWORD"]
                    password_hash = generate_password_hash(admin_password)
                    try:
                        cursor.execute(
                            """
                            INSERT INTO users (role, username, name, password_hash)
                            VALUES ('admin', %s, %s, %s)
                            """,
                            (admin_username, admin_username, password_hash),
                        )
                    except pymysql.err.IntegrityError:
                        # Another Gunicorn worker created the initial admin concurrently.
                        pass

            conn.commit()
            logger.info("Database schema verified and ready.")
            return
        except Exception as exc:
            last_error = exc
            logger.warning(
                "Database initialization attempt %s/%s failed: %s",
                attempt,
                retries,
                exc,
            )
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass
            if attempt < retries:
                time.sleep(delay_seconds)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    logger.error("Could not initialize database after %s attempts: %s", retries, last_error)


def sync_released_products(conn):
    """Automatically transition Early Access products to Public on/after their release date."""
    today = date.today()
    with conn.cursor() as cursor:
        cursor.execute(
            """
            UPDATE products
            SET status = 'public'
            WHERE status = 'early_access'
              AND release_date IS NOT NULL
              AND release_date <= %s
            """,
            (today,),
        )
    conn.commit()
