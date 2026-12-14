import requests
from datetime import datetime, timezone, timedelta


def _daily_documents(base, total_documents, days=7):
    try:
        response = requests.post(
            f"{base}/logs-*/_search",
            params={"ignore_unavailable": "true"},
            json={
                "size": 0,
                "query": {"range": {"timestamp": {"gte": f"now-{days - 1}d/d"}}},
                "aggs": {"per_day": {"date_histogram": {
                    "field": "timestamp", "calendar_interval": "day"}}}
            },
            timeout=5
        )
        response.raise_for_status()
        buckets = response.json()["aggregations"]["per_day"]["buckets"]
    except Exception:
        return []

    counts = {b["key_as_string"][:10]: b["doc_count"] for b in buckets}
    today = datetime.now(timezone.utc).date()
    window = [(today - timedelta(days=i)).isoformat()
              for i in range(days - 1, -1, -1)]
    running = total_documents - sum(counts.get(d, 0) for d in window)
    result = []
    for d in window:
        running += counts.get(d, 0)
        result.append({"date": d, "total": running})
    return result


def get_elasticsearch_metadata(es_url):
    base = es_url.rstrip("/")

    def fetch(path, params=None):
        response = requests.get(
            f"{base}/{path}",
            params=params,
            timeout=10
        )
        response.raise_for_status()
        return response.json()

    cluster = fetch("_cluster/health")
    info = fetch("")
    indices = fetch("_cat/indices", {
        "format": "json",
        "bytes": "b",
        "expand_wildcards": "all"
    })

    application_indices = [
        index for index in indices
        if index["index"].startswith(("logs-", ".ds-logs-"))
    ]

    total_docs = sum(int(i.get("docs.count") or 0) for i in application_indices)
    daily = _daily_documents(base, total_docs)

    return {
        "technology": "Elasticsearch",
        "version": info["version"]["number"],
        "cluster_name": cluster["cluster_name"],
        "cluster_status": cluster["status"],
        "nodes": cluster["number_of_nodes"],
        "active_shards": cluster["active_shards"],
        "unassigned_shards": cluster["unassigned_shards"],
        "total_indices": len(application_indices),
        "total_documents": sum(
            int(i.get("docs.count") or 0)
            for i in application_indices
        ),
        "storage_bytes": sum(
            int(i.get("store.size") or 0)
            for i in application_indices
        ),
        "indices": application_indices,
        "daily_documents": daily,
        "collected_at": datetime.now(timezone.utc).isoformat()
    }


def get_mongodb_metadata(db):
    stats = db.command("dbStats")
    collections = []

    for name in db.list_collection_names():
        details = db.command("collStats", name)

        collections.append({
            "name": name,
            "documents": details.get("count", 0),
            "storage_bytes": details.get("storageSize", 0),
            "indexes": details.get("nindexes", 0)
        })

    return {
        "technology": "MongoDB",
        "version": db.client.server_info()["version"],
        "database": db.name,
        "total_collections": stats.get("collections", 0),
        "total_documents": stats.get("objects", 0),
        "storage_bytes": stats.get("storageSize", 0),
        "total_indexes": stats.get("indexes", 0),
        "collections": collections,
        "collected_at": datetime.now(timezone.utc).isoformat()
    }


def get_redis_metadata(redis_client):
    info = redis_client.info()

    hits = info.get("keyspace_hits", 0)
    misses = info.get("keyspace_misses", 0)
    total = hits + misses

    return {
        "technology": "Redis",
        "version": info.get("redis_version"),
        "total_keys": redis_client.dbsize(),
        "memory_bytes": info.get("used_memory", 0),
        "peak_memory_bytes": info.get("used_memory_peak", 0),
        "connected_clients": info.get("connected_clients", 0),
        "cache_hits": hits,
        "cache_misses": misses,
        "cache_hit_rate": round(hits / total * 100, 2) if total else None,
        "expired_keys": info.get("expired_keys", 0),
        "evicted_keys": info.get("evicted_keys", 0),
        "uptime_seconds": info.get("uptime_in_seconds", 0),
        "collected_at": datetime.now(timezone.utc).isoformat()
    }


def get_logstash_metadata(url="http://logstash:9600"):
    base = url.rstrip("/")

    response = requests.get(
        f"{base}/_node/stats/pipelines",
        timeout=2
    )
    response.raise_for_status()
    data = response.json()

    pipelines = []

    for name, pipeline in data.get("pipelines", {}).items():
        events = pipeline.get("events", {})

        pipelines.append({
            "name": name,
            "events_in": events.get("in", 0),
            "events_out": events.get("out", 0),
            "events_filtered": events.get("filtered", 0),
            "duration_ms": events.get("duration_in_millis", 0),
            "queue_type": pipeline.get("queue", {}).get("type"),
            "workers": pipeline.get("pipeline", {}).get("workers")
        })

    return {
        "technology": "Logstash",
        "version": data.get("version"),
        "total_pipelines": len(pipelines),
        "total_events_in": sum(p["events_in"] for p in pipelines),
        "total_events_out": sum(p["events_out"] for p in pipelines),
        "pipelines": pipelines,
        "collected_at": datetime.now(timezone.utc).isoformat()
    }


def get_kafka_metadata():
    from kafka import KafkaConsumer
    from kafka.admin import KafkaAdminClient
    from kafka.structs import TopicPartition

    bootstrap = "kafka:9092"
    topic_name = "ecommerce-logs"
    group_name = "ecommerce-log-processors"

    admin = KafkaAdminClient(
        bootstrap_servers=bootstrap,
        client_id="nexora-metadata",
        request_timeout_ms=5000
    )
    consumer = KafkaConsumer(bootstrap_servers=bootstrap)

    try:
        topic = admin.describe_topics([topic_name])[0]
        partitions = topic["partitions"]

        topic_partitions = [
            TopicPartition(topic_name, p["partition"])
            for p in partitions
        ]

        ends = consumer.end_offsets(topic_partitions)
        starts = consumer.beginning_offsets(topic_partitions)

        offsets = admin.list_consumer_group_offsets(group_name)

        lag = sum(
            max(0, ends[p] - offset.offset)
            for p, offset in offsets.items()
            if p.topic == topic_name and p in ends
        )

        return {
            "technology": "Apache Kafka",
            "version": "3.9.1",
            "bootstrap_servers": bootstrap,
            "topic": topic_name,
            "partitions": len(partitions),
            "replication_factor": (
                len(partitions[0]["replicas"]) if partitions else 0
            ),
            "total_messages": sum(
                ends[p] - starts[p] for p in topic_partitions
            ),
            "consumer_group": group_name,
            "consumer_lag": lag,
            "collected_at": datetime.now(timezone.utc).isoformat()
        }
    finally:
        consumer.close()
        admin.close()
