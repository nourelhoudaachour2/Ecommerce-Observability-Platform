import pytest

from datetime import datetime, timezone
from unittest.mock import MagicMock, patch
from bson import ObjectId

from app.services.alert_engine import (
    parse_timestamp,
    get_window,
    validate_condition,
    matches_condition,
    is_error,
    evaluate_alerts
)


def test_parse_timestamp():
    result = parse_timestamp("2026-12-09T10:16:01Z")
    assert result.tzinfo == timezone.utc
    assert result.hour == 10


def test_invalid_timestamp():
    with pytest.raises(ValueError):
        parse_timestamp("invalid")


def test_window_grouping():
    timestamp = parse_timestamp("2026-12-09T10:17:42Z")

    assert get_window(timestamp, 5) == datetime(
        2026, 12, 9, 10, 15, tzinfo=timezone.utc
    )


def test_default_condition():
    assert validate_condition({"level": "ERROR"}) == (
        5, 1, "warning", "match"
    )


@pytest.mark.parametrize("condition", [
    {},
    {"unknown": "value"},
    {"level": "ERROR", "severity": "invalid"},
    {"level": "ERROR", "threshold": 0},
    {"level": "ERROR", "window_minutes": 0},
    {"level": "ERROR", "window_minutes": 1441},
    {"level": "ERROR", "type": "invalid"},
    {"type": "error_rate", "threshold": 101},
    {"status_code": "500"},
    {"response_time_ms": {"invalid": 500}},
    {"response_time_ms": {"gt": "500"}},
    {"level": {"gt": 1}},
])
def test_invalid_conditions(condition):
    with pytest.raises(ValueError):
        validate_condition(condition)


def test_exact_match():
    assert matches_condition(
        {"level": "ERROR", "service": "payment-service"},
        {"level": "ERROR", "service": "payment-service"}
    )


def test_service_mismatch():
    assert not matches_condition(
        {"service": "order-service"},
        {"service": "payment-service"}
    )


@pytest.mark.parametrize("value,expected", [
    (499, False),
    (500, False),
    (501, True),
    (1500, True),
    (None, False),
])
def test_slow_response(value, expected):
    assert matches_condition(
        {"response_time_ms": value},
        {"response_time_ms": {"gt": 500}}
    ) == expected


@pytest.mark.parametrize("log,expected", [
    ({"level": "ERROR", "status_code": 400}, True),
    ({"level": "INFO", "status_code": 500}, True),
    ({"level": "INFO", "status_code": 200}, False),
    ({"level": "WARN", "status_code": 404}, False),
])
def test_error_detection(log, expected):
    assert is_error(log) == expected


def make_rule(condition):
    return {
        "_id": ObjectId(),
        "name": "Test Alert",
        "enabled": True,
        "condition": condition
    }


def make_logs(count, errors):
    return [
        {
            "_id": str(i),
            "_source": {
                "timestamp": "2026-12-09T10:16:00Z",
                "service": "payment-service",
                "level": "ERROR" if i < errors else "INFO",
                "status_code": 500 if i < errors else 200
            }
        }
        for i in range(count)
    ]


def run_engine(rules, logs):
    db = MagicMock()
    db.alerts.find.return_value = rules
    db.alert_events.bulk_write.return_value.upserted_count = 1
    db.alert_events.bulk_write.return_value.modified_count = 0
    db.alert_events.count_documents.return_value = 1

    with patch(
        "app.services.alert_engine.Elasticsearch"
    ), patch(
        "app.services.alert_engine.helpers.scan",
        return_value=logs
    ):
        result = evaluate_alerts("http://mock:9200", db)

    return result, db


def test_alert_generation():
    result, db = run_engine(
        [make_rule({"level": "ERROR", "threshold": 3})],
        make_logs(10, 5)
    )

    assert result["logs_analyzed"] == 10
    assert result["alerts_detected"] == 1
    assert result["alerts_created"] == 1
    db.alert_events.bulk_write.assert_called_once()


def test_threshold_not_reached():
    result, db = run_engine(
        [make_rule({"level": "ERROR", "threshold": 10})],
        make_logs(10, 5)
    )

    assert result["alerts_detected"] == 0
    db.alert_events.bulk_write.assert_not_called()


def test_error_rate_triggered():
    result, _ = run_engine(
        [make_rule({
            "type": "error_rate",
            "threshold": 30,
            "severity": "critical"
        })],
        make_logs(10, 5)
    )

    assert result["alerts_detected"] == 1


def test_error_rate_not_triggered():
    result, _ = run_engine(
        [make_rule({
            "type": "error_rate",
            "threshold": 50
        })],
        make_logs(10, 5)
    )

    assert result["alerts_detected"] == 0


def test_insufficient_error_rate_sample():
    result, _ = run_engine(
        [make_rule({
            "type": "error_rate",
            "threshold": 20
        })],
        make_logs(5, 5)
    )

    assert result["alerts_detected"] == 0


def test_invalid_rule_skipped():
    result, _ = run_engine(
        [make_rule({"unknown": True})],
        make_logs(10, 5)
    )

    assert len(result["invalid_rules"]) == 1
    assert result["alerts_detected"] == 0


def test_invalid_log_skipped():
    logs = make_logs(10, 5)
    logs[0]["_source"]["timestamp"] = "invalid"

    result, _ = run_engine(
        [make_rule({"level": "ERROR"})],
        logs
    )

    assert result["invalid_logs"] == 1
    assert result["logs_analyzed"] == 9


def test_stable_fingerprint():
    rule = make_rule({"level": "ERROR"})
    logs = make_logs(10, 5)

    _, db1 = run_engine([rule], logs)
    _, db2 = run_engine([rule], logs)

    operation1 = db1.alert_events.bulk_write.call_args.args[0][0]
    operation2 = db2.alert_events.bulk_write.call_args.args[0][0]

    assert operation1._filter == operation2._filter
    assert operation1._upsert is True


def test_preserve_alert_status():
    _, db = run_engine(
        [make_rule({"level": "ERROR"})],
        make_logs(10, 5)
    )

    operation = db.alert_events.bulk_write.call_args.args[0][0]

    assert "status" not in operation._doc["$set"]
    assert operation._doc["$setOnInsert"]["status"] == "active"
