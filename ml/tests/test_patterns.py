from datetime import datetime, timedelta, timezone

import pytest

from patterns import analyse, to_template

NOW = datetime(2026, 12, 30, tzinfo=timezone.utc)


def row(message, days=20, count=10):
    seen = NOW - timedelta(days=days)
    return {"message": message, "count": count, "errors": 0, "services": ["a"],
            "first_seen": seen, "last_seen": seen}


@pytest.mark.parametrize("message, template", [
    ("User 42 paid 19.99", "User <number> paid <number>"),
    ("Login from 10.0.0.7 by sami@example.com", "Login from <ip> by <email>"),
    ("Call https://api.test/v1?x=1 failed", "Call <url> failed"),
    ("Order ORD-361432 created", "Order <id> created"),
])
def test_variable_parts_are_replaced(message, template):
    assert to_template(message) == template


def test_same_template_is_counted_once():
    patterns, _ = analyse([row("Order 1 created"), row("Order 2 created", count=5)], NOW)
    assert [(p.template, p.count) for p in patterns] == [("Order <number> created", 15)]


def test_similar_messages_share_a_group():
    patterns, quality = analyse([row(m) for m in (
        "Payment accepted", "Payment accepted (slow response)",
        "Stock level checked", "Stock level updated", "User logged in",
    )], NOW)
    group = {p.template: p.group for p in patterns}
    assert group["Payment accepted"] == group["Payment accepted (slow response)"]
    assert group["Stock level checked"] == group["Stock level updated"]
    assert len(set(group.values())) == 3 and quality > 0


def test_only_recent_messages_are_new():
    patterns, _ = analyse(
        [row("Payment accepted"), row("Payment accepted abroad", 1), row("Disk failure", 1)], NOW)
    found = {p.template: (p.is_new, p.novelty) for p in patterns}
    assert found["Payment accepted"] == (False, 0.0)
    assert found["Disk failure"] == (True, 1.0)
    assert 0 < found["Payment accepted abroad"][1] < 1


def test_nothing_is_new_without_history_and_empty_input_is_accepted():
    patterns, _ = analyse([row("A message", 1), row("An error", 1)], NOW)
    assert not any(p.is_new for p in patterns)
    assert analyse([], NOW) == ([], None)
