import os
from datetime import timedelta
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


class Config:
    IS_PRODUCTION = _env_bool("PRODUCTION", False) or bool(os.environ.get("RAILWAY_ENVIRONMENT"))
    DEBUG = False if IS_PRODUCTION else _env_bool("FLASK_DEBUG", False)
    TESTING = False

    SECRET_KEY = os.environ.get("SECRET_KEY", "")

    # Initial Admin Credentials (seeded once on first run)
    ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "Ragul").strip() or "Ragul"
    ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "Ragul3512") or "Ragul3512"

    # MySQL Connection (Railway standard variable names)
    MYSQL_HOST = os.environ.get("MYSQLHOST", "127.0.0.1")
    MYSQL_PORT = int(os.environ.get("MYSQLPORT", "3306") or "3306")
    MYSQL_USER = os.environ.get("MYSQLUSER", "root")
    MYSQL_PASSWORD = os.environ.get("MYSQLPASSWORD", "")
    MYSQL_DATABASE = os.environ.get("MYSQLDATABASE", "railstore")

    # Upload Storage (Railway Volume with local fallback)
    _volume_mount = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH", "").strip()
    UPLOAD_FOLDER = (
        os.path.join(_volume_mount, "uploads")
        if _volume_mount
        else os.path.join(BASE_DIR, "uploads")
    )
    MAX_CONTENT_LENGTH = 5 * 1024 * 1024  # 5 MB max upload
    ALLOWED_IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}

    # Secure Session Cookies
    SESSION_COOKIE_NAME = "railstore_session"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = IS_PRODUCTION
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)

    # Login Rate Limiting
    MAX_LOGIN_ATTEMPTS = 5
    MAX_IP_ATTEMPTS = 20
    LOGIN_LOCKOUT_MINUTES = 15
