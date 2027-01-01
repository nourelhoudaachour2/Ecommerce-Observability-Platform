"""Service ml-worker : lit Elasticsearch, detecte les anomalies et les enregistre dans MongoDB."""
import hashlib
import logging
import os
import signal
import threading
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

from elasticsearch import Elasticsearch
from pymongo import MongoClient, UpdateOne

from detector import (
    ALL, ERROR_LEVELS, AnomalyDetector, Bucket, NotEnoughData, fill_gaps, floor_time,
    group_incidents
)

logger = logging.getLogger("nexora.ml_worker")

INDEX = "logs-ecommerce"
DAYS = int(os.getenv("ML_HISTORY_DAYS", "30"))
MINUTES = int(os.getenv("ML_BUCKET_MINUTES", "60"))
INTERVAL = max(30, int(os.getenv("ML_INTERVAL_SECONDS", "120")))
CONTEXT_FIELDS = {
    "message": "message.keyword", "event": "event", "status_code": "status_code",
    "user_id": "user_id", "ip_address": "ip_address",
}


def read_buckets(es, minutes, now):
    """Nombre de logs, erreurs et temps de reponse median, par service et par tranche."""
    metrics = {
        "errors": {"filter": {"terms": {"level": list(ERROR_LEVELS)}}},
        "latency": {"percentiles": {"field": "response_time_ms", "percents": [50]}},
    }
    buckets, chunk = [], timedelta(days=5)
    begin = floor_time(now - timedelta(days=DAYS), 24 * 60)
    while begin <= now:
        finish = begin + chunk
        response = es.search(index=INDEX, size=0, query={"range": {"timestamp": {
            "gte": begin.isoformat(), "lt": min(finish, now).isoformat()
        }}}, aggs={"times": {
            "date_histogram": {
                "field": "timestamp", "fixed_interval": f"{minutes}m", "min_doc_count": 1,
            },
            "aggs": {**metrics, "services": {
                "terms": {"field": "service", "size": 50}, "aggs": metrics,
            }},
        }})
        for time in response["aggregations"]["times"]["buckets"]:
            start = datetime.fromtimestamp(time["key"] / 1000, timezone.utc)
            for name, data in [(ALL, time)] + [(s["key"], s) for s in time["services"]["buckets"]]:
                latency = data["latency"]["values"]["50.0"]
                buckets.append(Bucket(
                    name, start, data["doc_count"], data["errors"]["doc_count"], latency or None
                ))
        begin = finish
    return fill_gaps(buckets, minutes, floor_time(now, minutes))


def describe(incident):
    """Phrase qui explique l'anomalie, a partir de sa tranche la plus forte."""
    r, b = incident.peak, incident.peak.bucket
    where = "the whole platform" if b.service == ALL else b.service
    return {
        "surge": f"Traffic surge on {where}: {b.count} logs, about {r.expected_count:.0f} expected",
        "drop": f"Missing logs on {where}: {b.count} received, about {r.expected_count:.0f} expected",
        "errors": f"Error burst on {where}: {b.errors} errors out of {b.count} logs",
        "latency": f"Slow responses on {where}: {b.latency or 0:.0f} ms, "
                   f"{r.expected_latency:.0f} ms usually",
    }[incident.kind]


def influencers(es, incident):
    """Valeurs qui concentrent au moins 30 % des logs concernes : les causes probables."""
    if incident.kind == "drop":
        return []
    filters = [{"range": {"timestamp": {
        "gte": incident.start.isoformat(), "lt": incident.end.isoformat()
    }}}]
    if incident.service != ALL:
        filters.append({"term": {"service": incident.service}})
    if incident.kind == "errors":
        filters.append({"terms": {"level": list(ERROR_LEVELS)}})
    fields = dict(CONTEXT_FIELDS)
    if incident.service == ALL:
        fields["service"] = "service"
    response = es.search(
        index=INDEX, size=0, track_total_hits=True, query={"bool": {"filter": filters}},
        aggs={name: {"terms": {"field": path, "size": 1}} for name, path in fields.items()},
    )
    total = response["hits"]["total"]["value"]
    found = [
        {"field": name, "value": str(top["key"]), "count": top["doc_count"],
         "share": round(top["doc_count"] / total, 2)}
        for name in fields for top in response["aggregations"][name]["buckets"]
        if total >= 3 and top["doc_count"] / total >= 0.3
    ]
    return sorted(found, key=lambda x: -x["share"])


def to_document(incident, minutes, causes, now):
    r, b = incident.peak, incident.peak.bucket
    return {
        "service": incident.service, "kind": incident.kind, "score": r.score,
        "start": incident.start, "end": incident.end, "bucket_minutes": minutes,
        "description": describe(incident), "influencers": causes,
        "observed": {"logs": b.count, "errors": b.errors, "response_time_ms": b.latency},
        "expected": {
            "logs": round(r.expected_count, 1), "errors": round(r.expected_errors, 1),
            "response_time_ms": round(r.expected_latency),
        },
        "updated_at": now,
    }


def identifier(incident, minutes):
    key = f"{incident.service}|{incident.kind}|{minutes}|{incident.start.isoformat()}"
    return hashlib.sha256(key.encode()).hexdigest()[:24]


def run_once(es, db, minutes=MINUTES, now=None):
    """Un passage complet : apprentissage, detection, enregistrement."""
    now = now or datetime.now(timezone.utc)
    status = {"bucket_minutes": minutes, "history_days": DAYS, "last_run": now}
    try:
        buckets = read_buckets(es, minutes, now)
        detector = AnomalyDetector(minutes).fit(buckets)
    except NotEnoughData as error:
        status.update(status="waiting", message=str(error))
        db["ml_status"].update_one({"_id": "anomalies"}, {"$set": status}, upsert=True)
        return []

    results = detector.score(buckets, incomplete_from=floor_time(now, minutes))
    incidents = group_incidents(results, minutes)
    operations = [
        UpdateOne({"_id": identifier(i, minutes)}, {
            "$set": to_document(i, minutes, influencers(es, i), now),
            "$setOnInsert": {"detected_at": now},
        }, upsert=True)
        for i in incidents
    ]
    if operations:
        db["anomalies"].bulk_write(operations, ordered=False)
    # Une anomalie recente que le modele ne confirme plus est retiree
    db["anomalies"].delete_many({
        "bucket_minutes": minutes, "updated_at": {"$lt": now},
        "start": {"$gte": min(b.start for b in buckets)},
    })
    status.update(
        status="ready", message="", model="Isolation Forest", anomalies=len(incidents),
        trained_buckets=detector.trained_buckets, active_days=len(detector.active_days),
        services=len(detector.hourly) - 1,
    )
    db["ml_status"].update_one({"_id": "anomalies"}, {"$set": status}, upsert=True)
    return incidents


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    logging.getLogger("elastic_transport").setLevel(logging.WARNING)
    es = Elasticsearch(os.getenv("ES_URL", "http://elasticsearch:9200"), request_timeout=60)
    user, password = (quote_plus(os.getenv(k, "")) for k in ("MONGO_USER", "MONGO_PASSWORD"))
    client = MongoClient(
        f"mongodb://{user}:{password}@{os.getenv('MONGO_HOST', 'mongodb')}:27017/?authSource=admin"
    )
    db = client[os.getenv("MONGO_DB", "logs_platform")]
    stop = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda *_: stop.set())

    logger.info("ML worker started: %s min buckets, every %s s", MINUTES, INTERVAL)
    while not stop.is_set():
        try:
            incidents = run_once(es, db)
            logger.info("Detection completed | Anomalies: %s", len(incidents))
        except Exception:
            logger.exception("Detection failed")
        stop.wait(INTERVAL)
    client.close()


if __name__ == "__main__":
    main()
