import json
import logging
import os
from threading import Lock
from kafka import KafkaProducer
from kafka.errors import KafkaError

logger = logging.getLogger(__name__)

_producer = None
_lock = Lock()


def get_producer():
    global _producer

    if _producer is None:
        with _lock:
            if _producer is None:
                _producer = KafkaProducer(
                    bootstrap_servers=os.getenv(
                        "KAFKA_BOOTSTRAP_SERVERS", "kafka:9092"
                    ),
                    value_serializer=lambda v: json.dumps(
                        v, default=str
                    ).encode("utf-8"),
                    acks="all",
                    retries=5,
                    compression_type="gzip",
                    linger_ms=10,
                    batch_size=32768,
                    max_in_flight_requests_per_connection=1,
                    request_timeout_ms=30000,
                    max_block_ms=10000
                )
    return _producer


def publish_log(log):
    if not isinstance(log, dict):
        raise ValueError("Log must be a dictionary")

    try:
        future = get_producer().send(
            "ecommerce-logs",
            value=log
        )
        future.get(timeout=30)
        return True

    except (KafkaError, Exception):
        logger.exception("Kafka publishing failed")
        return False


def close_producer():
    global _producer

    with _lock:
        if _producer is not None:
            _producer.close(timeout=10)
            _producer = None


def publish_logs(logs):
    try:
        producer = get_producer()
        futures = [
            producer.send("ecommerce-logs", value=log)
            for log in logs
        ]
        for future in futures:
            future.get(timeout=30)
        producer.flush(timeout=30)
        return len(futures)
    except Exception:
        logger.exception("Kafka batch publishing failed")
        return 0
