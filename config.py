import os
from dotenv import load_dotenv

load_dotenv()


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


class Config:
    SECRET_KEY = os.getenv("FLASK_SECRET_KEY", "")
    DEBUG = _env_bool("FLASK_DEBUG", False)
    PORT = int(os.getenv("PORT", "5000"))

    AWS_REGION = os.getenv("AWS_REGION", "us-east-1")
    SNS_TOPIC_ARN = os.getenv("SNS_TOPIC_ARN", "").strip()

    USERS_TABLE = os.getenv("DYNAMODB_USERS_TABLE", "movie_magic_users")
    MOVIES_TABLE = os.getenv("DYNAMODB_MOVIES_TABLE", "movie_magic_movies")
    SHOWS_TABLE = os.getenv("DYNAMODB_SHOWS_TABLE", "movie_magic_shows")
    BOOKINGS_TABLE = os.getenv("DYNAMODB_BOOKINGS_TABLE", "movie_magic_bookings")
    SEATS_TABLE = os.getenv("DYNAMODB_SEATS_TABLE", "movie_magic_seats")

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _env_bool("COOKIE_SECURE", False)
    PERMANENT_SESSION_LIFETIME = 86400  # 24 hours

    MAX_SEATS_PER_BOOKING = 10
    ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@moviemagic.example").strip().lower()
    ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
    ADMIN_NAME = os.getenv("ADMIN_NAME", "Movie Magic Admin").strip()
