import hashlib
import json
import logging

from datetime import datetime, timezone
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
    "window_minutes"
}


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

    if rule_type not in {"match", "error_rate"}:
        raise ValueError("Unsupported rule type")

    threshold = condition.get("threshold", 1)

    if type(threshold) not in (int, float) or threshold <= 0:
        raise ValueError("Invalid threshold")

    if rule_type == "error_rate" and threshold > 100:
        raise ValueError("Error rate cannot exceed 100")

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
        log.get("level") == "ERROR"
        or (
            type(status) is int
            and status >= 500
        )
    )


def evaluate_alerts(es_url, db):
    es = Elasticsearch([es_url])

    rules = list(
        db.alerts.find({"enabled": True})
    )

    collection = db.alert_events

    collection.create_index(
        "fingerprint", unique=True
    )

    collection.create_index([
        ("status", 1),
        ("last_seen", -1)
    ])

    collection.create_index([
        ("severity", 1),
        ("service", 1)
    ])

    logs = []
    invalid_logs = 0

    try:
        for hit in helpers.scan(
            es,
            index=INDEX,
            query={"query": {"match_all": {}}},
            size=1000,
            request_timeout=60
        ):
            log = dict(hit["_source"])

            try:
                log["_timestamp"] = parse_timestamp(
                    log.get("timestamp")
                )
            except (ValueError, TypeError, OverflowError):
                invalid_logs += 1
                continue

            log["_log_id"] = hit["_id"]
            logs.append(log)

    finally:
        es.transport.close()

    operations = []
    invalid_rules = []
    matched_rules = 0
    now = datetime.now(timezone.utc)

    for rule in rules:
        condition = rule.get("condition", {})

        try:
            window, threshold, severity, rule_type = (
                validate_condition(condition)
            )
        except ValueError as error:
            invalid_rules.append({
                "rule": rule.get("name"),
                "error": str(error)
            })
            continue

        groups = defaultdict(list)

        for log in logs:
            if not matches_condition(log, condition):
                continue

            service = log.get("service") or "unknown"

            bucket = get_window(
                log["_timestamp"], window
            )

            groups[(service, bucket)].append(log)

        rule_triggered = False

        for (service, bucket), group in groups.items():

            if rule_type == "error_rate":
                matched = [
                    log for log in group
                    if is_error(log)
                ]

                # Avoid misleading rates from tiny samples.
                if len(group) < 10:
                    continue

                observed = (
                    len(matched) / len(group)
                ) * 100

                if observed <= threshold:
                    continue

                unit = "percent"

            else:
                matched = group
                observed = len(matched)
                unit = "occurrences"

                if observed < threshold:
                    continue

            if not matched:
                continue

            matched.sort(
                key=lambda log: (
                    log["_timestamp"],
                    log["_log_id"]
                )
            )

            identity = json.dumps({
                "rule_id": str(rule["_id"]),
                "condition": condition,
                "service": service,
                "window": bucket.isoformat()
            }, sort_keys=True)

            fingerprint = hashlib.sha256(
                identity.encode()
            ).hexdigest()

            first = matched[0]
            last = matched[-1]

            message = (
                f"{rule['name']} detected in {service}: "
                f"{round(observed, 2)} {unit}"
            )

            document = {
                "rule_id": str(rule["_id"]),
                "rule_name": rule["name"],
                "service": service,
                "severity": severity,
                "message": message,
                "condition": condition,
                "occurrences": len(matched),
                "observed_value": round(observed, 2),
                "threshold": threshold,
                "unit": unit,
                "window_minutes": window,
                "window_start": bucket,
                "first_seen": first["_timestamp"],
                "last_seen": last["_timestamp"],
                "sample_log_ids": [
                    log["_log_id"]
                    for log in matched[-20:]
                ],
                "source": INDEX,
                "updated_at": now
            }

            operations.append(
                UpdateOne(
                    {"fingerprint": fingerprint},
                    {
                        "$set": document,
                        "$setOnInsert": {
                            "fingerprint": fingerprint,
                            "status": "active",
                            "created_at": now
                        }
                    },
                    upsert=True
                )
            )

            rule_triggered = True

        if rule_triggered:
            matched_rules += 1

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
