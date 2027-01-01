from datetime import datetime, timedelta, timezone

import mongomock
import numpy as np

import worker
from detector import ALL

NOW = datetime(2026, 12, 20, 12, 30, tzinfo=timezone.utc)
SURGE = datetime(2026, 12, 18, 10, tzinfo=timezone.utc)


class FakeElasticsearch:
    """Repond comme Elasticsearch, avec 10 a 14 logs par heure et un pic le 18 decembre."""

    def __init__(self, days=15):
        self.first = NOW - timedelta(days=days)

    def search(self, index, size, query, aggs, **_):
        if "messages" in aggs:
            old, new = ((NOW - timedelta(days=d)).timestamp() * 1000 for d in (14, 1))
            return {"aggregations": {"messages": {"buckets": [
                {"key": text, "doc_count": 5, "errors": {"doc_count": 1},
                 "services": {"buckets": [{"key": "cart-service"}]},
                 "first": {"value": first}, "last": {"value": new}}
                for text, first in (("Item 1 added", old), ("Item 2 added", old), ("Disk full", new))
            ]}}}
        if "times" not in aggs:
            return {"hits": {"total": {"value": 100}}, "aggregations": {
                name: {"buckets": [{"key": "x", "doc_count": 80 if name == "event" else 5}]}
                for name in aggs
            }}
        limits = query["range"]["timestamp"]
        time, end = (datetime.fromisoformat(limits[k]) for k in ("gte", "lt"))
        rng, buckets = np.random.default_rng(3), []
        while time < end:
            if time >= self.first:
                n = 90 if time == SURGE else int(rng.integers(10, 15))
                data = {"doc_count": n, "errors": {"doc_count": 50 if n == 90 else 1},
                        "latency": {"values": {"50.0": float(rng.integers(90, 110))}}}
                buckets.append({"key": time.timestamp() * 1000, **data, "services": {
                    "buckets": [{"key": "cart-service", **data}]}})
            time += timedelta(hours=1)
        return {"aggregations": {"times": {"buckets": buckets}}}


def test_run_saves_anomalies_and_status():
    db = mongomock.MongoClient().db
    worker.run_once(FakeElasticsearch(), db, now=NOW)
    saved = list(db.anomalies.find({"kind": "surge"}))
    assert {a["service"] for a in saved} == {ALL, "cart-service"}
    assert all(a["start"] == SURGE.replace(tzinfo=None) and a["score"] > 80 for a in saved)
    assert [c["field"] for c in saved[0]["influencers"]] == ["event"]
    assert "90 logs" in saved[0]["description"]
    assert db.ml_status.find_one()["status"] == "ready"


def test_second_run_does_not_duplicate_and_removes_old_results():
    db = mongomock.MongoClient().db
    worker.run_once(FakeElasticsearch(), db, now=NOW)
    first = db.anomalies.count_documents({})
    db.anomalies.insert_one({"_id": "old", "bucket_minutes": 60, "start": SURGE,
                             "updated_at": NOW - timedelta(days=1)})
    worker.run_once(FakeElasticsearch(), db, now=NOW + timedelta(minutes=2))
    assert db.anomalies.count_documents({}) == first


def test_waits_for_enough_history():
    db = mongomock.MongoClient().db
    assert worker.run_once(FakeElasticsearch(days=1), db, now=NOW) == []
    assert db.ml_status.find_one()["status"] == "waiting"


def test_patterns_are_saved_and_replaced():
    db = mongomock.MongoClient().db
    db.log_patterns.insert_one({"_id": "old", "updated_at": NOW - timedelta(days=1)})
    worker.update_patterns(FakeElasticsearch(), db, now=NOW)
    saved = {p["template"]: (p["count"], p["is_new"]) for p in db.log_patterns.find()}
    assert saved == {"Item <number> added": (10, False), "Disk full": (5, True)}


def test_forecast_ignores_detected_incidents():
    db = mongomock.MongoClient().db
    worker.run_once(FakeElasticsearch(), db, now=NOW)
    worker.update_forecast(FakeElasticsearch(), db, now=NOW)
    saved = db.forecasts.find_one({"_id": "errors"})
    assert 22 <= saved["usual_per_day"] <= 26  # 1 erreur par heure, sans le pic de 50
    assert saved["next_days"][0]["time"] == datetime(2026, 12, 21)
    assert [h["abnormal"] for h in saved["history"] if h["time"] == datetime(2026, 12, 18)] == [True]
    worker.update_forecast(FakeElasticsearch(days=1), mongomock.MongoClient().db, now=NOW)
