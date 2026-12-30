import redis
from elasticsearch import Elasticsearch
from pymongo import MongoClient


def check_elasticsearch(cfg):
    return Elasticsearch(cfg["ES_URL"], request_timeout=3).ping()


def check_mongodb(cfg):
    client = MongoClient(cfg["MONGO_URI"], serverSelectionTimeoutMS=3000)
    try:
        client.admin.command("ping")
        return True
    finally:
        client.close()


def check_redis(cfg):
    client = redis.Redis(
        host=cfg["REDIS_HOST"], port=cfg["REDIS_PORT"], socket_connect_timeout=3
    )
    return client.ping()


def check_all(cfg):
    checks = {
        "elasticsearch": check_elasticsearch,
        "mongodb": check_mongodb,
        "redis": check_redis,
    }
    results = {}
    for name, fn in checks.items():
        try:
            results[name] = "up" if fn(cfg) else "down"
        except Exception as exc:
            results[name] = f"down: {type(exc).__name__}"
    return results
