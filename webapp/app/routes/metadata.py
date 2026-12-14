from flask import Blueprint, current_app, jsonify
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from redis import Redis
import os

from ..services.metadata_service import (
    get_elasticsearch_metadata,
    get_mongodb_metadata,
    get_redis_metadata,
    get_logstash_metadata,
    get_kafka_metadata
)

bp = Blueprint("metadata", __name__)


@bp.route("/metadata", methods=["GET"])
def metadata():
    """
    Collect technical metadata from platform components.
    ---
    tags:
      - Metadata Management
    responses:
      200:
        description: Metadata collection results by technology
      503:
        description: All metadata collectors unavailable
    """
    config = current_app.config
    db = current_app.extensions["mongo_db"]
    logger = current_app.logger

    es_url = config.get("ES_URL") or os.getenv(
        "ES_URL", "http://elasticsearch:9200"
    )

    redis_url = config.get("REDIS_URL") or os.getenv(
        "REDIS_URL", "redis://redis:6379/0"
    )

    redis_client = Redis.from_url(
        redis_url,
        socket_connect_timeout=5,
        socket_timeout=5
    )

    collectors = {
        "elasticsearch": lambda: get_elasticsearch_metadata(es_url),
        "mongodb": lambda: get_mongodb_metadata(db),
        "redis": lambda: get_redis_metadata(redis_client),
        "logstash": get_logstash_metadata,
        "kafka": get_kafka_metadata
    }

    def collect(name, collector):
        try:
            return name, {
                "status": "available",
                "metadata": collector()
            }
        except Exception:
            logger.exception("Metadata collection failed: %s", name)
            return name, {
                "status": "unavailable",
                "metadata": None,
                "error": "Metadata collection unavailable"
            }

    try:
        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = [
                executor.submit(collect, name, collector)
                for name, collector in collectors.items()
            ]
            results = dict(f.result() for f in futures)
    finally:
        redis_client.close()

    available = sum(
        item["status"] == "available"
        for item in results.values()
    )

    return jsonify({
        "status": (
            "success" if available == len(collectors)
            else "partial" if available else "unavailable"
        ),
        "total_components": len(collectors),
        "available_components": available,
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "components": results
    }), 200 if available else 503
