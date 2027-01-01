from datetime import datetime
from unittest.mock import patch

import mongomock
import pytest

from app import create_app

ID = "a" * 24


@pytest.fixture
def client():
    app = create_app()
    db = mongomock.MongoClient().db
    for i, (kind, score) in enumerate((("surge", 91.0), ("errors", 60.0))):
        db.anomalies.insert_one({
            "_id": ID if i == 0 else "b" * 24, "service": "payment-service", "kind": kind,
            "score": score, "start": datetime(2026, 12, 18 + i, 10),
            "end": datetime(2026, 12, 18 + i, 11), "bucket_minutes": 60,
        })
    with patch.dict(app.extensions, mongo_db=db):
        client = app.test_client()
        client.db = db
        yield client


def test_list_and_filters(client):
    data = client.get("/api/anomalies").json
    assert [a["kind"] for a in data["anomalies"]] == ["errors", "surge"]
    assert data["anomalies"][0]["start"] == "2026-12-19T10:00:00+00:00"
    assert client.get("/api/anomalies?min_score=80").json["total"] == 1
    assert client.get("/api/anomalies?kind=errors&service=other").json["total"] == 0


@pytest.mark.parametrize("query", ["page=0", "page=x", "per_page=500", "min_score=x", "kind=other"])
def test_invalid_parameters(client, query):
    assert client.get(f"/api/anomalies?{query}").status_code == 400


def test_status(client):
    assert client.get("/api/anomalies/status").json["status"] == "waiting"
    client.db.ml_status.insert_one(
        {"_id": "anomalies", "status": "ready", "last_run": datetime(2026, 12, 20)}
    )
    assert client.get("/api/anomalies/status").json["last_run"].startswith("2026-12-20")


def test_detail_contains_logs_and_context(client):
    with patch("app.routes.anomalies.Elasticsearch") as es:
        es.return_value.search.side_effect = [
            {"hits": {"total": {"value": 1}, "hits": [{"_id": "1", "_source": {"level": "INFO"}}]}},
            {"aggregations": {"times": {"buckets": [
                {"key": 1, "doc_count": 9, "errors": {"doc_count": 2}}]}}},
        ]
        data = client.get(f"/api/anomalies/{ID}").json
    assert data["logs"] == [{"id": "1", "level": "INFO"}]
    assert data["context"] == [{"time": 1, "logs": 9, "errors": 2}]


def test_unknown_anomaly(client):
    assert client.get("/api/anomalies/" + "c" * 24).status_code == 404
    assert client.get("/api/anomalies/other").status_code == 404


def test_elasticsearch_down(client):
    from elasticsearch import ConnectionError
    with patch("app.routes.anomalies.Elasticsearch") as es:
        es.return_value.search.side_effect = ConnectionError("down")
        assert client.get(f"/api/anomalies/{ID}").status_code == 503
