import os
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
