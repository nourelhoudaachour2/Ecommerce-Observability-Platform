import hashlib
import json
import logging
import re

from datetime import datetime, timedelta, timezone
from collections import defaultdict

from elasticsearch import Elasticsearch, helpers
from pymongo import UpdateOne

logger = logging.getLogger(__name__)

INDEX = "logs-ecommerce"
DEFAULT_WINDOW = 5

SEVERITIES = {"critical", "high", "warning", "info"}

FILTER_FIELDS = {
    "level",
    "service",
    "status_code",
    "response_time_ms",
    "event",
    "method",
    "endpoint"
}

META_FIELDS = {
    "type",
    "severity",
    "threshold",
    "window_minutes",
    "pattern",
    "cooldown_minutes"
}

RULE_TYPES = {"match", "error_rate", "pattern", "silence"}
ALL_SERVICES = "all-services"
MAX_PATTERN = 200


def parse_timestamp(value):
    if not isinstance(value, str):
        raise ValueError("Invalid timestamp")

    timestamp = datetime.fromisoformat(
        value.replace("Z", "+00:00")
    )

    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)

    return timestamp.astimezone(timezone.utc)


def get_window(timestamp, minutes):
    seconds = minutes * 60
    epoch = int(timestamp.timestamp())

    return datetime.fromtimestamp(
        epoch - epoch % seconds,
        tz=timezone.utc
    )


def validate_condition(condition):
    if not isinstance(condition, dict):
        raise ValueError("Condition must be an object")

    unknown = set(condition) - FILTER_FIELDS - META_FIELDS

    if unknown:
        raise ValueError(
            f"Unsupported condition fields: {sorted(unknown)}"
        )

    severity = condition.get("severity", "warning")

    if severity not in SEVERITIES:
        raise ValueError("Invalid severity")

    window = condition.get(
        "window_minutes", DEFAULT_WINDOW
    )

    if type(window) is not int or not 1 <= window <= 1440:
        raise ValueError("Invalid window_minutes")

    rule_type = condition.get("type", "match")

    if not isinstance(rule_type, str) or rule_type not in RULE_TYPES:
        raise ValueError("Unsupported rule type")

    threshold = condition.get("threshold", 1)

    if type(threshold) not in (int, float) or threshold <= 0:
        raise ValueError("Invalid threshold")

    if rule_type == "error_rate" and threshold > 100:
        raise ValueError("Error rate cannot exceed 100")

    cooldown = condition.get("cooldown_minutes", 0)

    if type(cooldown) is not int or not 0 <= cooldown <= 1440:
        raise ValueError("Invalid cooldown_minutes")

    if rule_type == "pattern":
        pattern = condition.get("pattern")
        if not isinstance(pattern, str) or not 1 <= len(pattern) <= MAX_PATTERN:
            raise ValueError("A text pattern is required (200 characters maximum)")
        try:
            re.compile(pattern)
        except re.error as error:
            raise ValueError(f"Invalid text pattern: {error}") from error

    if rule_type == "silence" and set(condition) & (FILTER_FIELDS - {"service"}):
        raise ValueError("A missing logs rule accepts only a service")

    if rule_type == "match":
        if not set(condition).intersection(FILTER_FIELDS):
            raise ValueError("At least one filter is required")

    for field in FILTER_FIELDS.intersection(condition):
        value = condition[field]

        if isinstance(value, dict):
            if field not in {
                "response_time_ms", "status_code"
            }:
                raise ValueError("Invalid range field")

            if not value or set(value) - {
                "gt", "gte", "lt", "lte"
            }:
                raise ValueError("Invalid range operator")

            if any(
                type(v) not in (int, float)
                for v in value.values()
            ):
                raise ValueError("Invalid range value")

        elif field in {"status_code", "response_time_ms"}:
            if type(value) not in (int, float):
                raise ValueError("Invalid numeric filter")

        elif not isinstance(value, str):
            raise ValueError("Invalid text filter")

    return window, threshold, severity, rule_type


def matches_condition(log, condition):
    for field in FILTER_FIELDS.intersection(condition):
        expected = condition[field]
        actual = log.get(field)

        if isinstance(expected, dict):
            if type(actual) not in (int, float):
                return False

            for operator, limit in expected.items():
                if operator == "gt" and not actual > limit:
                    return False

                if operator == "gte" and not actual >= limit:
                    return False

                if operator == "lt" and not actual < limit:
                    return False

                if operator == "lte" and not actual <= limit:
                    return False

        elif actual != expected:
            return False

    return True


def is_error(log):
    status = log.get("status_code")

    return (
        log.get("level") in ("ERROR", "CRITICAL")
        or (
            type(status) is int
            and status >= 500
        )
    )


def read_logs(es, since=None):
    """Logs avec leur date lue ; seulement ceux d'apres `since` si elle est donnee."""
    query = {"range": {"timestamp": {"gte": since.isoformat()}}} if since else {"match_all": {}}
    logs, invalid = [], 0
    for hit in helpers.scan(
        es, index=INDEX, query={"query": query}, size=1000, request_timeout=60
    ):
        log = dict(hit["_source"])
        try:
            log["_timestamp"] = parse_timestamp(log.get("timestamp"))
        except (ValueError, TypeError, OverflowError):
            invalid += 1
            continue
        log["_log_id"] = hit["_id"]
        logs.append(log)
    return logs, invalid


def find_silence(rule, es, window, now):
    """Aucun log depuis `window` minutes : une alerte, datee du dernier log recu."""
    service = rule["condition"].get("service")
    query = {"range": {"timestamp": {"lte": now.isoformat()}}}
    if service:
        query = {"bool": {"filter": [query, {"term": {"service": service}}]}}
    hits = es.search(
        index=INDEX, size=1, query=query, sort=[{"timestamp": "desc"}], source=["timestamp"]
    )["hits"]["hits"]
    if not hits:
        return []
    last = parse_timestamp(hits[0]["_source"]["timestamp"])
    minutes = int((now - last).total_seconds() // 60)
    if minutes < window:
        return []
    log = {"_timestamp": last, "_log_id": hits[0]["_id"]}
    return [(service or ALL_SERVICES, last, [log], minutes, "minutes without logs")]


def find_matches(rule, logs, window, threshold, rule_type):
    """Groupes de logs, par service et par fenetre de temps, qui depassent le seuil."""
    condition = rule["condition"]
    pattern = re.compile(condition["pattern"], re.I) if rule_type == "pattern" else None
    groups = defaultdict(list)
    for log in logs:
        if not matches_condition(log, condition):
            continue
        if pattern and not pattern.search(str(log.get("message") or "")[:1000]):
            continue
        groups[log.get("service") or "unknown", get_window(log["_timestamp"], window)].append(log)

    found = []
    for (service, bucket), group in groups.items():
        if rule_type == "error_rate":
            # Trop peu de logs donneraient un taux trompeur
            if len(group) < 10:
                continue
            matched = [log for log in group if is_error(log)]
            observed, unit = len(matched) / len(group) * 100, "percent"
            if observed <= threshold:
                continue
        else:
            matched, observed, unit = group, len(group), "occurrences"
            if observed < threshold:
                continue
        matched.sort(key=lambda log: (log["_timestamp"], log["_log_id"]))
        found.append((service, bucket, matched, observed, unit))
    return sorted(found, key=lambda item: item[1], reverse=True)


def find_alerts(rule, logs, es, now):
    """Alertes d'une regle, les plus recentes d'abord ; ValueError si elle est invalide."""
    condition = rule.get("condition", {})
    window, threshold, severity, rule_type = validate_condition(condition)
    found = (
        find_silence(rule, es, window, now) if rule_type == "silence"
        else find_matches(rule, logs, window, threshold, rule_type)
    )
    identity = {k: v for k, v in condition.items() if k != "cooldown_minutes"}
    alerts = []
    for service, bucket, matched, observed, unit in found:
        key = json.dumps({
            "rule_id": str(rule["_id"]),
            "condition": identity,
            "service": service,
            "window": bucket.isoformat()
        }, sort_keys=True)
        alerts.append({
            "fingerprint": hashlib.sha256(key.encode()).hexdigest(),
            "rule_id": str(rule["_id"]),
            "rule_name": rule["name"],
            "service": service,
            "severity": severity,
            "message": f"{rule['name']} detected in {service}: {round(observed, 2)} {unit}",
            "condition": condition,
            "occurrences": len(matched),
            "observed_value": round(observed, 2),
            "threshold": window if rule_type == "silence" else threshold,
            "unit": unit,
            "window_minutes": window,
            "window_start": bucket,
            "first_seen": matched[0]["_timestamp"],
            "last_seen": matched[-1]["_timestamp"],
            "sample_log_ids": [log["_log_id"] for log in matched[-20:]],
            "source": INDEX,
            "updated_at": now
        })
    return alerts


def outside_cooldown(alerts, minutes, collection, now):
    """Pendant le repos d'une regle, garde l'alerte en cours et n'en cree pas d'autre."""
    kept, used = [], set()
    for alert in alerts:
        known = collection.find_one({"fingerprint": alert["fingerprint"]}, {"_id": 1})
        if not known:
            recent = collection.find_one({
                "rule_id": alert["rule_id"], "service": alert["service"],
                "created_at": {"$gte": now - timedelta(minutes=minutes)},
            }, {"_id": 1})
            if recent or alert["service"] in used:
                continue
        used.add(alert["service"])
        kept.append(alert)
    return kept


def preview_rule(es_url, condition, days=7):
    """Ce que la regle aurait donne sur les derniers jours, sans rien enregistrer."""
    now = datetime.now(timezone.utc)
    rule = {"_id": "preview", "name": "Preview", "condition": condition}
    validate_condition(condition)
    es = Elasticsearch([es_url])
    try:
        logs = []
        if condition.get("type") != "silence":
            logs, _ = read_logs(es, now - timedelta(days=days))
        return find_alerts(rule, logs, es, now), len(logs)
    finally:
        es.transport.close()


def evaluate_alerts(es_url, db, recent_hours=None):
    """Evalue les regles actives sur tous les logs, ou sur les dernieres heures seulement."""
    now = datetime.now(timezone.utc)
    es = Elasticsearch([es_url])
    rules = list(db.alerts.find({"enabled": True}))
    collection = db.alert_events
    collection.create_index("fingerprint", unique=True)
    collection.create_index([("status", 1), ("last_seen", -1)])
    collection.create_index([("severity", 1), ("service", 1)])

    operations, invalid_rules, matched_rules = [], [], 0
    try:
        since = now - timedelta(hours=recent_hours) if recent_hours else None
        logs, invalid_logs = read_logs(es, since)
        for rule in rules:
            try:
                alerts = find_alerts(rule, logs, es, now)
            except ValueError as error:
                invalid_rules.append({"rule": rule.get("name"), "error": str(error)})
                continue
            cooldown = rule["condition"].get("cooldown_minutes", 0)
            if cooldown:
                alerts = outside_cooldown(alerts, cooldown, collection, now)
            matched_rules += bool(alerts)
            for alert in alerts:
                # La gravite n'est ecrite qu'a la creation : l'escalade peut l'augmenter
                first = {"severity": alert.pop("severity"), "status": "active", "created_at": now}
                operations.append(UpdateOne(
                    {"fingerprint": alert["fingerprint"]},
                    {"$set": alert, "$setOnInsert": first}, upsert=True
                ))
    finally:
        es.transport.close()

    created = 0
    updated = 0

    for start in range(0, len(operations), 500):
        result = collection.bulk_write(
            operations[start:start + 500],
            ordered=False
        )

        created += result.upserted_count
        updated += result.modified_count

    return {
        "logs_analyzed": len(logs),
        "invalid_logs": invalid_logs,
        "rules_evaluated": len(rules),
        "rules_triggered": matched_rules,
        "invalid_rules": invalid_rules,
        "alerts_detected": len(operations),
        "alerts_created": created,
        "alerts_updated": updated,
        "total_alerts": collection.count_documents({})
    }
