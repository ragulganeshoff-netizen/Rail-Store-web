import re
from datetime import date, datetime
from urllib.parse import urlparse

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$")
PHONE_ALLOWED_RE = re.compile(r"^[0-9+\-\s()]{7,20}$")
FILE_SIZE_RE = re.compile(r"^(\d+(?:\.\d{1,2})?)\s*(B|KB|MB|GB)$", re.IGNORECASE)
GITHUB_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._\-]+$")


def validate_name(value: str, label: str = "Name"):
    cleaned = (value or "").strip()
    if len(cleaned) < 2 or len(cleaned) > 100:
        return None, f"{label} must be between 2 and 100 characters."
    return cleaned, None


def validate_production_name(value: str):
    cleaned = (value or "").strip()
    if len(cleaned) < 2 or len(cleaned) > 140:
        return None, "Production (company) name must be between 2 and 140 characters."
    return cleaned, None


def validate_email(value: str):
    cleaned = (value or "").strip().lower()
    if not cleaned or len(cleaned) > 190 or not EMAIL_RE.match(cleaned):
        return None, "Please enter a valid email address."
    return cleaned, None


def validate_phone(value: str):
    cleaned = (value or "").strip()
    if not PHONE_ALLOWED_RE.match(cleaned):
        return None, "Phone number must be 7-20 characters (digits, spaces, +, -, parentheses)."
    digits = re.sub(r"\D", "", cleaned)
    if len(digits) < 7 or len(digits) > 15:
        return None, "Phone number must contain between 7 and 15 digits."
    return cleaned, None


def validate_password(password: str, confirm_password: str):
    if not password or len(password) < 8 or len(password) > 128:
        return "Password must be between 8 and 128 characters."
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        return "Password must include at least one letter and one number."
    if password != (confirm_password or ""):
        return "Passwords do not match."
    return None


def validate_product_name(value: str):
    cleaned = (value or "").strip()
    if len(cleaned) < 2 or len(cleaned) > 150:
        return None, "Product name must be between 2 and 150 characters."
    return cleaned, None


def validate_file_size(value: str):
    cleaned = (value or "").strip()
    match = FILE_SIZE_RE.match(cleaned)
    if not match:
        return None, "File size must look like '24.5 MB', '800 KB', or '1.2 GB'."
    num = float(match.group(1))
    if num <= 0:
        return None, "File size must be greater than zero."
    unit = match.group(2).upper()
    normalized = f"{match.group(1)} {unit}"
    return normalized, None


def validate_github_url(value: str):
    cleaned = (value or "").strip()
    if not cleaned or len(cleaned) > 500:
        return None, "GitHub download link is required (max 500 characters)."

    parsed = urlparse(cleaned)
    if parsed.scheme != "https":
        return None, "GitHub download link must start with https://."
    if parsed.username or parsed.password:
        return None, "GitHub link cannot contain embedded credentials."
    if (parsed.hostname or "").lower() not in ("github.com", "www.github.com"):
        return None, "Only github.com links are allowed."

    segments = [seg for seg in parsed.path.split("/") if seg]
    if len(segments) < 2:
        return None, "GitHub link must point to a repository or release (https://github.com/owner/repo...)."
    if not GITHUB_SEGMENT_RE.match(segments[0]) or not GITHUB_SEGMENT_RE.match(segments[1]):
        return None, "GitHub owner and repository names contain invalid characters."

    return cleaned, None


def validate_product_status(value: str):
    cleaned = (value or "").strip().lower()
    if cleaned not in ("public", "early_access"):
        return None, "Status must be either Public or Early Access."
    return cleaned, None


def validate_release_date(value: str, status: str):
    cleaned = (value or "").strip()
    if not cleaned:
        return None, None

    try:
        parsed_date = datetime.strptime(cleaned, "%Y-%m-%d").date()
    except ValueError:
        return None, "Release date must be in YYYY-MM-DD format."

    if status == "early_access" and parsed_date < date.today():
        return None, "Release date for an Early Access product cannot be in the past."

    return parsed_date, None


def validate_feedback(subject: str, message: str):
    clean_subject = (subject or "").strip()
    clean_message = (message or "").strip()
    if len(clean_subject) < 3 or len(clean_subject) > 150:
        return None, None, "Subject must be between 3 and 150 characters."
    if len(clean_message) < 5 or len(clean_message) > 2000:
        return None, None, "Message must be between 5 and 2000 characters."
    return clean_subject, clean_message, None
