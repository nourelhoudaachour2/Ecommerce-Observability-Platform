from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import mongomock
import pytest

from app.services import alert_notifier as notifier

START = datetime(2027, 1, 1, 10, tzinfo=timezone.utc)
CONFIG = {
    "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/secret",
    "NOTIFY_MIN_SEVERITY": "high", "PUBLIC_URL": "http://localhost:8000",
}


@pytest.fixture
def db():
    database = mongomock.MongoClient().db
    notifier.start_date(database, START)
    return database


@pytest.fixture
def post():
    with patch.object(notifier.requests, "post") as mock, patch.object(notifier.time, "sleep"):
        mock.return_value = MagicMock(ok=True, status_code=204)
        yield mock


def add(db, **fields):
    db.alert_events.insert_one({
        "rule_id": "r1", "rule_name": "Payment Failure", "service": "payment-service",
        "severity": "high", "status": "active", "message": "6 logs", "observed_value": 6,
        "unit": "occurrences", "window_minutes": 5, "created_at": START + timedelta(minutes=1),
        "last_seen": START, **fields,
    })


def embeds(post):
    return [e for call in post.call_args_list for e in call.kwargs["json"]["embeds"]]


def test_new_alert_is_sent_once(db, post):
    add(db)
    now = START + timedelta(minutes=2)
    assert notifier.notify_new_alerts(db, CONFIG, now) == 1
    assert notifier.notify_new_alerts(db, CONFIG, now) == 0
    assert embeds(post)[0]["title"] == "HIGH: Payment Failure"


@pytest.mark.parametrize("fields", [
    {"severity": "warning"}, {"status": "resolved"},
    {"created_at": START - timedelta(days=1)}, {"last_seen": START - timedelta(days=5)},
    {"snoozed_until": START + timedelta(hours=1)},
])
def test_alerts_that_are_not_sent(db, post, fields):
    add(db, **fields)
    assert notifier.notify_new_alerts(db, CONFIG, START + timedelta(minutes=2)) == 0
    post.assert_not_called()


def test_same_rule_and_service_is_not_repeated(db, post):
    add(db)
    add(db, last_seen=START - timedelta(minutes=5))
    add(db, service="cart-service")
    assert notifier.notify_new_alerts(db, CONFIG, START + timedelta(minutes=2)) == 2
    add(db, created_at=START + timedelta(minutes=5))
    assert notifier.notify_new_alerts(db, CONFIG, START + timedelta(minutes=6)) == 0


def test_escalation_raises_severity_twice(db, post):
    add(db, severity="high")
    notifier.notify_new_alerts(db, CONFIG, START + timedelta(minutes=2))
    steps = []
    for minutes in (10, 17, 18, 62, 63):
        raised = notifier.escalate(db, CONFIG, START + timedelta(minutes=minutes))
        event = db.alert_events.find_one()
        steps.append((raised, event["severity"], event.get("escalation_level")))
    assert steps == [
        (0, "high", None), (1, "critical", 2), (0, "critical", 2), (1, "critical", 3),
        (0, "critical", 3),
    ]
    assert embeds(post)[-1]["title"].startswith("Level 3")


@pytest.mark.parametrize("status", ["acknowledged", "resolved"])
def test_handled_alert_is_not_escalated(db, post, status):
    add(db, status=status, notified=True)
    assert notifier.escalate(db, CONFIG, START + timedelta(hours=2)) == 0


def test_retry_then_success_and_final_refusal(post):
    busy = MagicMock(ok=False, status_code=429, headers={"Retry-After": "1"})
    post.side_effect = [busy, MagicMock(ok=True)]
    notifier.send_test(CONFIG, "Nour")
    assert post.call_count == 2
    post.side_effect = [MagicMock(ok=False, status_code=404, headers={})]
    with pytest.raises(notifier.NotificationError) as error:
        notifier.send_test(CONFIG, "Nour")
    assert "secret" not in str(error.value)


@pytest.mark.parametrize("url, ready", [
    ("https://discord.com/api/webhooks/1/x", True), ("", False),
    ("http://discord.com/api/webhooks/1/x", False), ("https://example.com/api/webhooks/1", False),
])
def test_only_discord_addresses_are_accepted(url, ready):
    assert notifier.discord_ready({"DISCORD_WEBHOOK_URL": url}) is ready
