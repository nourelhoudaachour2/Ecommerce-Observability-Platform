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


@patch("app.routes.search.helpers.scan")
def test_export_logs_csv(mock_scan):
    mock_scan.return_value = iter([{
        "_id": "test-1",
        "_source": {
            "timestamp": "2026-11-27T10:00:00Z",
            "level": "ERROR",
            "service": "payment-service",
            "event": "payment_failed",
            "message": "Payment failed",
            "status_code": 500
        }
    }])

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


@patch("app.routes.search.get_cached", return_value=None)
@patch("app.routes.search.Elasticsearch")
def test_sort_and_exact_total(mock_es, _cache):
    search = mock_es.return_value.search
    search.return_value = {"hits": {"total": {"value": 25000}, "hits": []}}
    response = setup_client().get("/logs?sort_by=level&sort=asc&per_page=50")
    body = search.call_args.kwargs["body"]
    assert body["sort"] == [{"level": {"order": "asc"}}, {"timestamp": {"order": "desc"}}]
    assert body["track_total_hits"] is True
    assert (response.json["total"], response.json["total_pages"]) == (25000, 200)


def test_invalid_sort_field_and_page_too_far():
    client = setup_client()
    assert client.get("/logs?sort_by=message").status_code == 400
    response = client.get("/logs?page=201&per_page=50")
    assert response.status_code == 400 and "filter" in response.json["error"]


@patch("app.routes.search.helpers.scan", return_value=iter([]))
def test_export_uses_dates_sort_and_the_same_search(mock_scan):
    response = setup_client().post("/logs/export", json={
        "query": "paymnt", "sort_by": "service", "sort": "asc",
        "filters": {"start_date": "2026-12-01", "end_date": "2026-12-31"},
    })
    assert response.status_code == 200
    query = mock_scan.call_args.kwargs["query"]
    assert query["sort"][0] == {"service": {"order": "asc"}}
    conditions = query["query"]["bool"]
    assert conditions["filter"] == [
        {"range": {"timestamp": {"gte": "2026-12-01", "lte": "2026-12-31"}}}
    ]
    from app.routes.search import TEXT_FIELDS
    from app.services.intelligent_search import fuzzy_text_query
    assert conditions["must"] == [fuzzy_text_query("paymnt", TEXT_FIELDS)]


def test_export_refuses_invalid_dates_and_sort():
    client = setup_client()
    for body in ({"filters": {"start_date": 5}}, {"sort_by": "message"}):
        assert client.post("/logs/export", json=body).status_code == 400
