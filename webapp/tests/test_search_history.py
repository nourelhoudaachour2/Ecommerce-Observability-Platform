from unittest.mock import patch

import pytest

from app import create_app


@pytest.fixture
def client():
    return create_app().test_client()


@pytest.fixture
def searched(client):
    """Une recherche deja faite : 12 resultats pour "payment"."""
    with patch("app.routes.search.Elasticsearch") as es:
        es.return_value.search.return_value = {"hits": {"total": {"value": 12}, "hits": []}}
        assert client.get("/logs?q=payment&page=1&per_page=5").status_code == 200
    return client


def test_search_history_pagination(searched):
    response = searched.get("/search-history?page=1&per_page=10")

    assert response.status_code == 200
    assert response.json["total"] == 1
    assert len(response.json["history"]) == 1


def test_search_history_invalid_pagination(client):
    assert client.get("/search-history?page=0").status_code == 400


def test_search_history_contains_metadata(searched):
    record = searched.get("/search-history").json["history"][0]

    assert record["query"] == "payment"
    assert record["result_count"] == 12
    assert "timestamp" in record
    assert "filters" in record


def test_search_history_detail_and_delete(searched):
    record = searched.get("/search-history").json["history"][0]
    address = f"/search-history/{record.get('id') or record['_id']}"

    assert searched.get(address).status_code == 200
    assert searched.delete(address).status_code == 204
    assert searched.get(address).status_code == 404
