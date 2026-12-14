import hmac
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from functools import wraps
from io import BytesIO

from flask import abort, current_app, flash, g, jsonify, redirect, request, session, url_for
from PIL import Image, UnidentifiedImageError

from db import get_db

SAFE_IMAGE_NAME_RE = re.compile(r"^[a-f0-9]{32}\.(png|jpg|webp)$")


def generate_csrf_token() -> str:
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def validate_csrf():
    if request.method in ("GET", "HEAD", "OPTIONS", "TRACE"):
        return

    session_token = session.get("csrf_token")
    submitted_token = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")

    if not session_token or not submitted_token:
        if request.is_json or request.headers.get("X-Requested-With") == "XMLHttpRequest":
            abort(403, description="Missing CSRF token.")
        flash("Your session expired or the form security token was missing. Please try again.", "error")
        abort(403, description="Missing CSRF token.")

    if not hmac.compare_digest(str(session_token), str(submitted_token)):
        abort(403, description="Invalid CSRF token.")


def load_current_user():
    g.current_user = None
    user_id = session.get("user_id")
    if not user_id:
        return

    try:
        conn = get_db()
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, role, username, name, production_name, email, is_blocked, created_at
                FROM users
                WHERE id = %s
                LIMIT 1
                """,
                (user_id,),
            )
            user = cursor.fetchone()
    except Exception:
        return

    if not user or user["is_blocked"]:
        session.clear()
        g.current_user = None
        if user and user["is_blocked"]:
            flash("Your account has been blocked by an administrator.", "error")
        return

    g.current_user = user


def dashboard_endpoint_for_role(role: str) -> str:
    mapping = {
        "admin": "admin.dashboard",
        "vendor": "vendor.dashboard",
        "user": "user.dashboard",
    }
    return mapping.get(role, "auth.login")


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.get("current_user") is None:
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return jsonify({"error": "Authentication required."}), 401
            flash("Please log in to continue.", "warning")
            return redirect(url_for("auth.login"))
        return view(*args, **kwargs)

    return wrapped


def role_required(*allowed_roles):
    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            user = g.get("current_user")
            if user is None:
                if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                    return jsonify({"error": "Authentication required."}), 401
                flash("Please log in to continue.", "warning")
                return redirect(url_for("auth.login"))
            if user["role"] not in allowed_roles:
                if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                    return jsonify({"error": "Access denied for your account role."}), 403
                abort(403, description="You do not have permission to access this resource.")
            return view(*args, **kwargs)

        return wrapped

    return decorator


def get_client_ip() -> str:
    ip = (request.remote_addr or "unknown").strip()
    return ip[:64]


def _utc_now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def check_login_rate_limit(conn, identifier: str, ip_address: str):
    """Return (allowed, minutes_remaining) using persistent MySQL attempt counters."""
    now = _utc_now_naive()
    max_attempts = current_app.config["MAX_LOGIN_ATTEMPTS"]
    max_ip_attempts = current_app.config["MAX_IP_ATTEMPTS"]

    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT failed_count, locked_until
            FROM login_attempts
            WHERE identifier = %s AND ip_address = %s
            LIMIT 1
            """,
            (identifier, ip_address),
        )
        row = cursor.fetchone()
        if row and row["locked_until"] and row["locked_until"] > now:
            remaining = max(1, int((row["locked_until"] - now).total_seconds() // 60) + 1)
            return False, remaining
        if row and row["locked_until"] and row["locked_until"] <= now and row["failed_count"] >= max_attempts:
            cursor.execute(
                """
                UPDATE login_attempts
                SET failed_count = 0, locked_until = NULL
                WHERE identifier = %s AND ip_address = %s
                """,
                (identifier, ip_address),
            )
            conn.commit()

        window_start = now - timedelta(minutes=current_app.config["LOGIN_LOCKOUT_MINUTES"])
        cursor.execute(
            """
            SELECT COALESCE(SUM(failed_count), 0) AS total_ip_failures
            FROM login_attempts
            WHERE ip_address = %s AND last_attempt_at >= %s
            """,
            (ip_address, window_start),
        )
        ip_row = cursor.fetchone()
        if ip_row and int(ip_row["total_ip_failures"]) >= max_ip_attempts:
            return False, current_app.config["LOGIN_LOCKOUT_MINUTES"]

    return True, 0


def record_failed_login(conn, identifier: str, ip_address: str):
    now = _utc_now_naive()
    max_attempts = current_app.config["MAX_LOGIN_ATTEMPTS"]
    lock_minutes = current_app.config["LOGIN_LOCKOUT_MINUTES"]

    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT id, failed_count, locked_until
            FROM login_attempts
            WHERE identifier = %s AND ip_address = %s
            LIMIT 1
            """,
            (identifier, ip_address),
        )
        row = cursor.fetchone()
        if row:
            new_count = 1 if (row["locked_until"] and row["locked_until"] <= now) else row["failed_count"] + 1
            locked_until = now + timedelta(minutes=lock_minutes) if new_count >= max_attempts else None
            cursor.execute(
                """
                UPDATE login_attempts
                SET failed_count = %s, locked_until = %s, last_attempt_at = %s
                WHERE id = %s
                """,
                (new_count, locked_until, now, row["id"]),
            )
        else:
            cursor.execute(
                """
                INSERT INTO login_attempts (identifier, ip_address, failed_count, locked_until, last_attempt_at)
                VALUES (%s, %s, 1, NULL, %s)
                """,
                (identifier, ip_address, now),
            )
    conn.commit()


def clear_login_attempts(conn, identifier: str, ip_address: str):
    with conn.cursor() as cursor:
        cursor.execute(
            """
            DELETE FROM login_attempts
            WHERE identifier = %s AND ip_address = %s
            """,
            (identifier, ip_address),
        )
    conn.commit()


def save_uploaded_image(file_storage, upload_folder: str):
    """Validate, sanitize (re-encode via Pillow), and store an uploaded image safely.

    Returns (filename, error_message).
    """
    if not file_storage or not file_storage.filename:
        return None, "Please select a product image to upload."

    original_name = file_storage.filename.strip()
    if "." not in original_name:
        return None, "Image file must have a valid extension (.png, .jpg, .jpeg, or .webp)."

    ext = original_name.rsplit(".", 1)[1].lower()
    allowed = current_app.config["ALLOWED_IMAGE_EXTENSIONS"]
    if ext not in allowed:
        return None, "Only PNG, JPG, JPEG, and WEBP images are allowed."

    raw_bytes = file_storage.read()
    max_bytes = current_app.config["MAX_CONTENT_LENGTH"]
    if not raw_bytes:
        return None, "Uploaded image file is empty."
    if len(raw_bytes) > max_bytes:
        return None, "Image file size must be 5 MB or smaller."

    try:
        with Image.open(BytesIO(raw_bytes)) as img:
            img.verify()
        with Image.open(BytesIO(raw_bytes)) as img:
            width, height = img.size
            if width < 16 or height < 16:
                return None, "Image dimensions are too small (minimum 16x16 pixels)."
            if width > 4096 or height > 4096:
                return None, "Image dimensions are too large (maximum 4096x4096 pixels)."

            # Re-encode cleanly to strip EXIF metadata and any embedded payloads.
            os.makedirs(upload_folder, exist_ok=True)
            out_ext = "jpg" if ext in ("jpg", "jpeg") else ext
            safe_filename = f"{uuid.uuid4().hex}.{out_ext}"
            dest_path = os.path.join(upload_folder, safe_filename)

            if out_ext == "jpg":
                converted = img.convert("RGB")
                converted.save(dest_path, format="JPEG", quality=88, optimize=True)
            elif out_ext == "png":
                mode = "RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB"
                converted = img.convert(mode)
                converted.save(dest_path, format="PNG", optimize=True)
            else:
                mode = "RGBA" if img.mode in ("RGBA", "LA", "P") else "RGB"
                converted = img.convert(mode)
                converted.save(dest_path, format="WEBP", quality=88)

            return safe_filename, None
    except (UnidentifiedImageError, OSError, ValueError):
        return None, "Uploaded file is not a valid image."


def delete_uploaded_image(filename: str, upload_folder: str):
    if not filename or not SAFE_IMAGE_NAME_RE.match(filename):
        return
    path = os.path.join(upload_folder, filename)
    if os.path.isfile(path):
        try:
            os.remove(path)
        except OSError:
            pass


def process_product_gallery_uploads(files, upload_folder: str, require_all: bool = False):
    """Validate and save up to 4 gallery images (gallery_image_1..gallery_image_4).

    Returns (dict_slot_to_filename, list_of_errors). Cleans up saved files on error.
    """
    saved_by_slot = {}
    errors = []

    for slot in range(1, 5):
        field_name = f"gallery_image_{slot}"
        file_storage = files.get(field_name)
        has_file = bool(file_storage and file_storage.filename and file_storage.filename.strip())

        if not has_file:
            if require_all:
                errors.append(f"Please upload Product Image {slot}.")
            continue

        saved_name, err = save_uploaded_image(file_storage, upload_folder)
        if err:
            errors.append(f"Product Image {slot}: {err}")
        else:
            saved_by_slot[slot] = saved_name

    if errors:
        for fname in saved_by_slot.values():
            delete_uploaded_image(fname, upload_folder)
        return {}, errors

    return saved_by_slot, []
