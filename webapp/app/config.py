import os
import secrets
from datetime import timedelta
from urllib.parse import quote_plus


class Config:
    ES_HOST = os.getenv("ES_HOST", "elasticsearch")
    ES_PORT = os.getenv("ES_PORT", "9200")
    ES_URL = f"http://{ES_HOST}:{ES_PORT}"

    MONGO_HOST = os.getenv("MONGO_HOST", "mongodb")
    MONGO_PORT = os.getenv("MONGO_PORT", "27017")
    MONGO_USER = os.getenv("MONGO_USER", "admin")
    MONGO_PASSWORD = os.getenv("MONGO_PASSWORD", "")
    MONGO_DB = os.getenv("MONGO_DB", "logs_platform")
    MONGO_URI = (
        f"mongodb://{quote_plus(MONGO_USER)}:{quote_plus(MONGO_PASSWORD)}"
        f"@{MONGO_HOST}:{MONGO_PORT}/?authSource=admin"
    )

    REDIS_HOST = os.getenv("REDIS_HOST", "redis")
    REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))

    # Sessions utilisateurs (stockees dans Redis)
    SECRET_KEY = os.getenv("SECRET_KEY") or secrets.token_hex(32)
    SESSION_TYPE = "redis"
    SESSION_KEY_PREFIX = "session:"
    SESSION_PERMANENT = False  # la session se ferme avec le navigateur, sauf "Keep me signed in"
    PERMANENT_SESSION_LIFETIME = timedelta(days=7)
    SESSION_COOKIE_NAME = "nexora_session"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    # A mettre a true quand l'application est en HTTPS
    SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "false").lower() == "true"

    # Notifications des alertes
    DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "").strip()
    NOTIFY_MIN_SEVERITY = os.getenv("NOTIFY_MIN_SEVERITY", "high").strip().lower()
    PUBLIC_URL = os.getenv("PUBLIC_URL", "http://localhost:8000").rstrip("/")
