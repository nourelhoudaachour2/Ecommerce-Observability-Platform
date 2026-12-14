from unittest.mock import patch
from app import create_app


def setup_client():
    app = create_app()
    app.config["TESTING"] = True
    return app.test_client()


@patch("app.routes.search.Elasticsearch")
def test_search_history_recorded(mock_es):
    mock_es.return_value.search.return_value = {
        "hits": {
            "total": {"value": 12},
            "hits": []
        }
    }

    client = setup_client()
    response = client.get("/logs?q=payment&page=1&per_page=5")

    assert response.status_code == 200


def test_search_history_pagination():
    client = setup_client()
    response = client.get("/search-history?page=1&per_page=10")

    assert response.status_code == 200
    assert response.json["total"] >= 1
    assert len(response.json["history"]) >= 1


def test_search_history_invalid_pagination():
    client = setup_client()
    response = client.get("/search-history?page=0")

    assert response.status_code == 400


def test_search_history_contains_metadata():
    client = setup_client()
    response = client.get("/search-history")

    assert response.status_code == 200

    record = response.json["history"][0]

    assert record["query"] == "payment"
    assert record["result_count"] == 12
    assert "timestamp" in record
    assert "filters" in record
