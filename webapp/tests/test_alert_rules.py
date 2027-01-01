"""Nouveaux types de regles, temps de repos, pause et commentaires."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import mongomock
import pytest

from app import create_app
from app.services.alert_engine import evaluate_alerts, find_alerts, validate_condition

NOW = datetime.now(timezone.utc).replace(microsecond=0)


def hit(number, minutes=0, **fields):
    return {"_id": str(number), "_source": {
        "timestamp": (NOW - timedelta(minutes=minutes)).isoformat(), "level": "ERROR",
        "service": "payment-service", "message": "Payment gateway timeout", **fields,
    }}


@pytest.fixture
def es():
    with patch("app.services.alert_engine.Elasticsearch") as client, \
            patch("app.services.alert_engine.helpers.scan") as scan:
        client.return_value.scan = scan
        yield client.return_value


@pytest.fixture
def client(es):
    app = create_app()
    with patch.dict(app.extensions, mongo_db=mongomock.MongoClient().db):
        client = app.test_client()
        client.db = app.extensions["mongo_db"]
        yield client


@pytest.mark.parametrize("condition", [
    {"type": "pattern"}, {"type": "pattern", "pattern": "("}, {"type": "pattern", "pattern": "x" * 201},
    {"type": "silence", "level": "ERROR"}, {"type": ["match"]}, {"type": "other"},
    {"level": "ERROR", "cooldown_minutes": -1},
])
def test_invalid_conditions(condition):
    with pytest.raises(ValueError):
        validate_condition(condition)


def test_text_rule(client, es):
    es.scan.return_value = [hit(1), hit(2), hit(3, message="Payment accepted")]
    body = {"condition": {"type": "pattern", "pattern": "TIMEOUT|down", "window_minutes": 1440}}
    data = client.post("/alerts/test", json=body).json
    assert sum(x["observed_value"] for x in data["examples"]) == 2
    assert client.db.alert_events.count_documents({}) == 0


def test_silence_rule(es):
    rule = {"_id": 1, "name": "No logs", "condition": {"type": "silence", "window_minutes": 60}}
    es.search.return_value = {"hits": {"hits": [hit(1, minutes=90)]}}
    alert = find_alerts(rule, [], es, NOW)[0]
    assert (alert["service"], alert["observed_value"]) == ("all-services", 90)
    es.search.return_value = {"hits": {"hits": [hit(1, minutes=30)]}}
    assert find_alerts(rule, [], es, NOW) == []


@pytest.mark.parametrize("cooldown, expected", [(0, 3), (1440, 1)])
def test_cooldown(client, es, cooldown, expected):
    db = client.db
    db.alerts.insert_one({"name": "Errors", "enabled": True, "condition": {
        "level": "ERROR", "window_minutes": 5, "cooldown_minutes": cooldown}})
    es.scan.return_value = [hit(1, 1), hit(2, 20), hit(3, 40)]
    evaluate_alerts("", db)
    evaluate_alerts("", db)
    assert db.alert_events.count_documents({}) == expected


def test_recent_hours_limit_the_search(client, es):
    es.scan.return_value = []
    evaluate_alerts("", client.db, recent_hours=48)
    assert "range" in es.scan.call_args.kwargs["query"]["query"]


def test_rule_is_checked_before_saving(client):
    body = {"name": "Bad", "condition": {"type": "pattern", "pattern": "("}}
    response = client.post("/alerts", json=body)
    assert response.status_code == 400 and "pattern" in response.json["error"]


def test_snooze_wake_up_and_comment(client):
    event = str(client.db.alert_events.insert_one({"status": "active"}).inserted_id)
    url = f"/alert-events/{event}"
    data = client.post(url + "/snooze", json={"minutes": 60}).json
    assert data["snoozed_until"] and data["status"] == "active"
    assert client.post(url + "/snooze", json={"minutes": 0}).json["snoozed_until"] is None
    assert client.post(url + "/snooze", json={"minutes": 7}).status_code == 400
    data = client.post(url + "/comments", json={"text": " Gateway restarted "}).json
    assert data["comments"][0]["text"] == "Gateway restarted"
    assert client.post(url + "/comments", json={"text": " "}).status_code == 400
    assert client.post("/alert-events/0/snooze", json={"minutes": 60}).status_code == 404


def test_notification_settings_hide_the_address(client):
    config = client.application.config
    assert client.get("/alerts/notifications").json["discord"] is False
    assert client.post("/alerts/notifications/test").status_code == 400
    with patch.dict(config, DISCORD_WEBHOOK_URL="https://discord.com/api/webhooks/1/secret"), \
            patch("app.routes.alerts.send_test") as send:
        response = client.get("/alerts/notifications")
        assert response.json["discord"] is True and b"secret" not in response.data
        assert client.post("/alerts/notifications/test").status_code == 200
        send.assert_called_once()


def test_mean_resolution_time(client):
    assert client.get("/alert-events/stats").json["mean_resolution_minutes"] is None
    client.db.alert_events.insert_one({
        "status": "resolved", "severity": "high", "service": "a", "rule_name": "b",
        "occurrences": 1, "window_start": NOW, "created_at": NOW,
        "status_updated_at": NOW + timedelta(minutes=30),
    })
    assert client.get("/alert-events/stats").json["mean_resolution_minutes"] == 30
