from unittest.mock import patch

import mongomock
import pytest

from app import create_app


@pytest.fixture
def client():
    app = create_app()
    with patch.dict(app.extensions, mongo_db=mongomock.MongoClient().db), \
            patch("app.routes.machine_learning.Elasticsearch") as es:
        empty = {"buckets": []}
        es.return_value.search.return_value = {
            "hits": {"total": {"value": 100}},
            "aggregations": {
                "tagged": {"doc_count": 90}, "ml_tags": empty, "email": empty, "url": empty,
                "username": empty, "category": {"buckets": [{"key": "payment", "doc_count": 90}]},
                "ip": {"buckets": [{"key": "10.0.0.7", "doc_count": 3}]},
            },
        }
        client = app.test_client()
        client.es = es
        yield client


def test_page_is_in_the_menu(client):
    page = client.get("/machine-learning")
    assert page.status_code == 200
    for path in ("/dashboard", "/log-explorer", "/alerts-page", "/analytics", "/users"):
        assert b'href="/machine-learning"' in client.get(path).data


def test_summary(client):
    data = client.get("/api/ml/summary").json
    assert (data["total_logs"], data["tagged_logs"], data["alert_min_score"]) == (100, 90, 80)
    assert data["categories"] == [{"value": "payment", "count": 90}]
    assert data["entities"]["ip"] == [{"value": "10.0.0.7", "count": 3}]


def test_alert_score_is_saved(client):
    assert client.put("/api/ml/settings", json={"alert_min_score": 90}).status_code == 200
    assert client.get("/api/ml/summary").json["alert_min_score"] == 90


@pytest.mark.parametrize("body", [None, {}, {"alert_min_score": 20}, {"alert_min_score": "90"}])
def test_invalid_score_is_refused(client, body):
    assert client.put("/api/ml/settings", json=body).status_code == 400


def test_elasticsearch_down(client):
    from elasticsearch import ConnectionError
    client.es.return_value.search.side_effect = ConnectionError("down")
    assert client.get("/api/ml/summary").status_code == 503
