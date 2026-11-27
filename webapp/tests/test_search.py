from unittest.mock import patch
from app import create_app


def setup_client():
    app = create_app()
    app.config["TESTING"] = True
    return app.test_client()


@patch("app.routes.search.Elasticsearch")
def test_search_logs(mock_es):
    mock_es.return_value.search.return_value = {
        "hits": {
            "total": {"value": 5000},
            "hits": [
                {
                    "_id": "test-1",
                    "_source": {
                        "level": "INFO",
                        "service": "catalog-service"
                    }
                }
            ]
        }
    }

    client = setup_client()
    response = client.get("/logs?per_page=5")

    assert response.status_code == 200
    assert response.json["total"] == 5000
    assert response.json["logs"][0]["level"] == "INFO"


def test_invalid_pagination():
    client = setup_client()
    response = client.get("/logs?page=0")

    assert response.status_code == 400


def test_invalid_sort():
    client = setup_client()
    response = client.get("/logs?sort=invalid")

    assert response.status_code == 400
@patch("app.routes.search.Elasticsearch")
def test_advanced_search(mock_es):
    mock_es.return_value.search.return_value = {
        "hits": {
            "total": {"value": 192},
            "hits": [
                {
                    "_id": "payment-1",
                    "_source": {
                        "service": "payment-service",
                        "level": "INFO"
                    }
                }
            ]
        }
    }

    client = setup_client()

    response = client.post(
        "/logs/search",
        json={
            "query": "payment",
            "filters": {"service": "payment-service"},
            "pagination": {"page": 1, "per_page": 5},
            "sort": "desc"
        }
    )

    assert response.status_code == 200
    assert response.json["total"] == 192
    assert response.json["logs"][0]["service"] == "payment-service"


def test_advanced_search_invalid_json():
    client = setup_client()
    response = client.post("/logs/search", data="invalid",
                           content_type="application/json")

    assert response.status_code == 400


def test_advanced_search_invalid_pagination():
    client = setup_client()

    response = client.post(
        "/logs/search",
        json={"pagination": {"page": 0, "per_page": 5}}
    )

    assert response.status_code == 400
@patch("app.routes.search.Elasticsearch")
def test_export_logs_csv(mock_es):
    mock_es.return_value.search.return_value = {
        "hits": {
            "hits": [
                {
                    "_id": "test-1",
                    "_source": {
                        "timestamp": "2026-11-27T10:00:00Z",
                        "level": "ERROR",
                        "service": "payment-service",
                        "event": "payment_failed",
                        "message": "Payment failed",
                        "status_code": 500
                    }
                }
            ]
        }
    }

    client = setup_client()

    response = client.post(
        "/logs/export",
        json={
            "filters": {
                "level": "ERROR",
                "service": "payment-service"
            },
            "query": "payment"
        }
    )

    assert response.status_code == 200
    assert "text/csv" in response.content_type
    assert "payment-service" in response.get_data(as_text=True)
    assert "timestamp" in response.get_data(as_text=True)


def test_export_logs_invalid_json():
    client = setup_client()

    response = client.post(
        "/logs/export",
        data="invalid",
        content_type="application/json"
    )

    assert response.status_code == 400
@patch("app.routes.search.Elasticsearch")
def test_get_log(mock_es):
    mock_es.return_value.get.return_value = {
        "_id": "log-123",
        "_source": {
            "level": "ERROR",
            "service": "payment-service",
            "message": "Payment failed"
        }
    }

    client = setup_client()
    response = client.get("/logs/log-123")

    assert response.status_code == 200
    assert response.json["id"] == "log-123"
    assert response.json["level"] == "ERROR"


@patch("app.routes.search.Elasticsearch")
def test_get_log_not_found(mock_es):
    from unittest.mock import MagicMock
    from elasticsearch.exceptions import NotFoundError

    mock_es.return_value.get.side_effect = NotFoundError(
        "not_found", MagicMock(), {}
    )

    client = setup_client()
    response = client.get("/logs/unknown-id")

    assert response.status_code == 404
    assert response.json["error"] == "Log not found"
