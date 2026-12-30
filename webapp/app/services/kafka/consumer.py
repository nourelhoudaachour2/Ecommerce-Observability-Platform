import json
import logging
import os

from kafka import KafkaConsumer
from elasticsearch import Elasticsearch, helpers

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("kafka-consumer")

TOPIC = "ecommerce-logs"
GROUP = "ecommerce-log-processors"
INDEX = "logs-ecommerce"
BATCH_SIZE = 50


def create_consumer():
    return KafkaConsumer(
        TOPIC,
        bootstrap_servers=os.getenv(
            "KAFKA_BOOTSTRAP_SERVERS", "kafka:9092"
        ),
        group_id=GROUP,
        enable_auto_commit=False,
        auto_offset_reset="earliest",
        max_poll_records=BATCH_SIZE,
        session_timeout_ms=45000,
        heartbeat_interval_ms=15000,
        max_poll_interval_ms=300000,
        request_timeout_ms=60000,
        value_deserializer=lambda value: json.loads(value),
    )


def process_batch(consumer, es, messages):
    actions = [
        {
            "_index": INDEX,
            "_source": message.value
        }
        for message in messages
    ]

    success, errors = helpers.bulk(
        es,
        actions,
        chunk_size=BATCH_SIZE,
        raise_on_error=False,
        raise_on_exception=True,
        request_timeout=30
    )

    if errors:
        raise RuntimeError(
            f"Elasticsearch indexing errors: {len(errors)}"
        )

    consumer.commit()
    logger.info("Successfully indexed and committed %s logs", success)


def main():
    consumer = create_consumer()

    es = Elasticsearch(
        os.getenv(
            "ELASTICSEARCH_URL",
            "http://elasticsearch:9200"
        ),
        request_timeout=30,
        max_retries=3,
        retry_on_timeout=True
    )

    logger.info("Kafka consumer started")

    try:
        while True:
            records = consumer.poll(
                timeout_ms=1000,
                max_records=BATCH_SIZE
            )

            for messages in records.values():
                if messages:
                    process_batch(consumer, es, messages)

    except KeyboardInterrupt:
        logger.info("Consumer stopping")

    finally:
        consumer.close()
        es.close()


if __name__ == "__main__":
    main()
