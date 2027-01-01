from datetime import datetime
from unittest.mock import patch

import mongomock
import pytest

from app import create_app

DAY = datetime(2026, 12, 30)


@pytest.fixture
def client():
    app = create_app()
    db = mongomock.MongoClient().db
    with patch.dict(app.extensions, mongo_db=db):
        client = app.test_client()
        client.db = db
        yield client


def test_messages_are_returned_by_group(client):
    for i, (text, group, new) in enumerate((
        ("Order created", 0, False), ("Order failed", 0, False), ("Disk <number> full", 1, True)
    )):
        client.db.log_patterns.insert_one({
            "_id": str(i), "template": text, "group": group, "count": 10 - i, "errors": i,
            "group_name": "Order created" if group == 0 else text,
            "is_new": new, "novelty": float(new), "first_seen": DAY,
        })
    data = client.get("/api/log-patterns").json
    assert [(g["name"], g["count"], len(g["messages"])) for g in data["groups"]] == [
        ("Order created", 19, 2), ("Disk <number> full", 8, 1)
    ]
    assert data["groups"][0]["messages"][0]["first_seen"] == "2026-12-30T00:00:00+00:00"
    assert client.get("/api/log-patterns?new=true").json["total"] == 1


def test_forecast(client):
    assert client.get("/api/forecast").json["status"] == "waiting"
    client.db.forecasts.insert_one({
        "_id": "errors", "trend": "stable", "next_days": [{"time": DAY, "expected": 9.8}]
    })
    data = client.get("/api/forecast").json
    assert data["status"] == "ready" and "_id" not in data
    assert data["next_days"][0]["time"].startswith("2026-12-30")
