"""Service ml-worker : lit Elasticsearch, analyse les logs et enregistre le resultat dans MongoDB."""
import hashlib
import logging
import os
import signal
import statistics
import threading
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

from elasticsearch import Elasticsearch
from pymongo import MongoClient, UpdateOne

from detector import (
    ALL, ERROR_LEVELS, AnomalyDetector, Bucket, NotEnoughData, fill_gaps, floor_time,
    group_incidents
)
from forecast import CONFIDENCE, ErrorForecaster
from patterns import analyse
from tagging import CategoryClassifier, tag_logs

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
            "response_time_ms": round(r.expected_latency) if r.expected_latency > 1 else None,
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
        save_status(db, "anomalies", status)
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
    save_status(db, "anomalies", status)
    return incidents


def save_status(db, name, status):
    db["ml_status"].update_one({"_id": name}, {"$set": status}, upsert=True)


def read_messages(es, now):
    """Chaque message distinct, avec son nombre, ses services et ses dates."""
    response = es.search(
        index=INDEX, size=0,
        query={"range": {"timestamp": {
            "gte": (now - timedelta(days=DAYS)).isoformat(), "lte": now.isoformat()
        }}},
        aggs={"messages": {
            "terms": {"field": "message.keyword", "size": 2000},
            "aggs": {
                "errors": {"filter": {"terms": {"level": list(ERROR_LEVELS)}}},
                "services": {"terms": {"field": "service", "size": 20}},
                "first": {"min": {"field": "timestamp"}},
                "last": {"max": {"field": "timestamp"}},
            },
        }},
    )

    def date(value):
        return datetime.fromtimestamp(value["value"] / 1000, timezone.utc)

    return [{
        "message": b["key"], "count": b["doc_count"], "errors": b["errors"]["doc_count"],
        "services": [s["key"] for s in b["services"]["buckets"]],
        "first_seen": date(b["first"]), "last_seen": date(b["last"]),
    } for b in response["aggregations"]["messages"]["buckets"]]


def update_patterns(es, db, now=None):
    """Groupes de messages similaires et nouveaux types de messages."""
    now = now or datetime.now(timezone.utc)
    patterns, quality = analyse(read_messages(es, now), now)
    operations = [
        UpdateOne({"_id": hashlib.sha256(p.template.encode()).hexdigest()[:24]}, {"$set": {
            "template": p.template, "example": p.example, "count": p.count, "errors": p.errors,
            "services": sorted(p.services), "first_seen": p.first_seen, "last_seen": p.last_seen,
            "group": p.group, "group_name": p.group_name,
            "is_new": p.is_new, "novelty": p.novelty, "updated_at": now,
        }}, upsert=True)
        for p in patterns
    ]
    if operations:
        db["log_patterns"].bulk_write(operations, ordered=False)
    db["log_patterns"].delete_many({"updated_at": {"$lt": now}})
    save_status(db, "patterns", {
        "status": "ready", "last_run": now, "messages": len(patterns),
        "groups": len({p.group for p in patterns}), "silhouette": quality,
    })
    return patterns


def update_forecast(es, db, now=None):
    """Nombre d'erreurs attendu dans les 24 heures et les 7 jours qui viennent."""
    now = now or datetime.now(timezone.utc)
    hours = [b for b in read_buckets(es, 60, now) if b.service == ALL]
    current, today = floor_time(now, 60), floor_time(now, 24 * 60)

    # Les incidents deja detectes et les jours sans activite ne sont pas un rythme normal
    abnormal = set()
    for a in db["anomalies"].find({"service": ALL}):
        time = floor_time(a["start"].replace(tzinfo=timezone.utc), 60)
        while time < a["end"].replace(tzinfo=timezone.utc):
            abnormal.add(time)
            time += timedelta(hours=1)
    logs, errors = defaultdict(int), defaultdict(int)
    for b in hours:
        day = floor_time(b.start, 24 * 60)
        logs[day] += b.count
        errors[day] += b.errors
    active = [n for n in logs.values() if n]
    minimum = 0.2 * statistics.median(active) if active else 0
    training = {
        b.start: b.errors for b in hours
        if b.start < current and b.start not in abnormal
        and logs[floor_time(b.start, 24 * 60)] > minimum
    }
    try:
        model = ErrorForecaster().fit(training)
    except NotEnoughData as error:
        save_status(db, "forecast", {"status": "waiting", "last_run": now, "message": str(error)})
        return None
    days = model.next_days(today + timedelta(days=1))
    trend, change = model.trend(days)
    result = {
        "updated_at": now, "confidence": CONFIDENCE, "model": "Poisson regression",
        "usual_per_day": round(model.usual_per_day, 1), "trend": trend, "change_percent": change,
        "history": [
            {"time": day, "errors": n, "abnormal": any(floor_time(t, 1440) == day for t in abnormal)}
            for day, n in sorted(errors.items())
        ],
        "next_hours": model.next_hours(current + timedelta(hours=1)),
        "next_days": days,
    }
    db["forecasts"].update_one({"_id": "errors"}, {"$set": result}, upsert=True)
    save_status(db, "forecast", {
        "status": "ready", "last_run": now, "message": "", "training_hours": len(training),
    })
    return result


# Champs ajoutes a l'index par ce service ; les champs existants ne changent pas
TAG_FIELDS = {
    "category": {"type": "keyword"},
    "category_confidence": {"type": "float"},
    "ml_tags": {"type": "keyword"},
    "entities": {"properties": {
        "ip": {"type": "ip", "ignore_malformed": True},
        "email": {"type": "keyword"}, "url": {"type": "keyword", "ignore_above": 1024},
        "username": {"type": "keyword"},
    }},
}
BATCH, MAX_BATCHES = 1000, 20


def update_tags(es, db, now=None):
    """Donne une categorie aux logs qui n'en ont pas encore. Le modele est reappris a chaque fois."""
    now = now or datetime.now(timezone.utc)
    es.indices.put_mapping(index=INDEX, properties=TAG_FIELDS)
    classifier = CategoryClassifier().fit([
        (m["message"], m["services"][0], m["count"]) for m in read_messages(es, now)
        if len(m["services"]) == 1
    ])
    tagged = 0
    for _ in range(MAX_BATCHES):
        hits = es.search(
            index=INDEX, size=BATCH,
            query={"bool": {"must_not": {"exists": {"field": "category"}}}},
            source=["message", "service", "level", "status_code", "response_time_ms"],
        )["hits"]["hits"]
        if not hits:
            break
        operations = []
        for hit, fields in zip(hits, tag_logs([h["_source"] for h in hits], classifier)):
            operations += [{"update": {"_id": hit["_id"]}}, {"doc": fields}]
        response = es.bulk(index=INDEX, operations=operations, refresh=True)
        done = sum(item["update"]["status"] == 200 for item in response["items"])
        tagged += done
        if not done:
            logger.warning("Tagging refused by Elasticsearch: %s", response["items"][0])
            break
    save_status(db, "tags", {"status": "ready", "last_run": now, "last_tagged": tagged})
    return tagged


DEFAULT_ALERT_SCORE = 80
ALERT_DAYS = 3


def update_alerts(es, db, now=None):
    """Cree des alertes dans Alert Center : anomalies fortes et hausse prevue des erreurs."""
    now = now or datetime.now(timezone.utc)
    settings = db["ml_settings"].find_one({"_id": "alerts"}) or {}
    limit = settings.get("min_score", DEFAULT_ALERT_SCORE)
    alerts = []
    for a in db["anomalies"].find({
        "score": {"$gte": limit}, "end": {"$gte": now - timedelta(days=ALERT_DAYS)}
    }):
        alerts.append({
            "fingerprint": f"ml-{a['_id']}", "rule_id": "ml-anomaly", "rule_name": "ML Anomaly",
            "service": a["service"], "severity": "critical" if a["score"] >= 95 else "high",
            "message": a["description"], "condition": {"type": "anomaly", "min_score": limit},
            "occurrences": a["observed"]["logs"], "observed_value": a["score"],
            "threshold": limit, "unit": "score", "window_minutes": a["bucket_minutes"],
            "window_start": a["start"], "first_seen": a["start"], "last_seen": min(
                a["end"], now.replace(tzinfo=None)),
        })
    forecast = db["forecasts"].find_one({"_id": "errors"})
    if forecast and forecast["trend"] == "rising":
        day = forecast["next_days"][0]
        alerts.append({
            "fingerprint": f"ml-forecast-{day['time']:%Y-%m-%d}", "rule_id": "ml-forecast",
            "rule_name": "Rising Error Trend", "service": ALL, "severity": "warning",
            "message": f"About {day['expected']:.0f} errors expected tomorrow, "
                       f"{forecast['usual_per_day']:.0f} usually",
            "condition": {"type": "forecast"}, "occurrences": round(day["expected"]),
            "observed_value": day["expected"], "threshold": forecast["usual_per_day"],
            "unit": "errors", "window_minutes": 1440, "window_start": now,
            "first_seen": now, "last_seen": now,
        })
    created = 0
    for alert in alerts:
        created += db["alert_events"].update_one({"fingerprint": alert["fingerprint"]}, {
            "$set": {
                **{k: v for k, v in alert.items() if k != "severity"},
                "source": INDEX, "sample_log_ids": [], "updated_at": now,
            },
            "$setOnInsert": {
                "severity": alert["severity"], "status": "active", "created_at": now
            },
        }, upsert=True).upserted_id is not None
    return created


# Ordre important : la prediction et les alertes utilisent les anomalies trouvees avant
TASKS = {
    "Detection": run_once, "Clustering": update_patterns, "Forecast": update_forecast,
    "Tagging": update_tags, "Alerts": update_alerts,
}


def summary(name, result):
    if not result:
        return "nothing new"
    if name in ("Tagging", "Alerts"):
        return f"{result} {'logs tagged' if name == 'Tagging' else 'new alerts'}"
    if name == "Forecast":
        tomorrow = result["next_days"][0]
        return f"Errors tomorrow: {tomorrow['expected']:.0f} ({tomorrow['low']}-{tomorrow['high']})"
    if name == "Clustering":
        groups = len({p.group for p in result})
        return f"{len(result)} messages, {groups} groups, {sum(p.is_new for p in result)} new"
    return f"Anomalies: {len(result)}"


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
        for name, task in TASKS.items():
            try:
                result = task(es, db)
                logger.info("%s completed | %s", name, summary(name, result))
            except Exception:
                logger.exception("%s failed", name)
        stop.wait(INTERVAL)
    client.close()


if __name__ == "__main__":
    main()
