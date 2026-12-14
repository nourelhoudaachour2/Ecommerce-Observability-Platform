from unittest.mock import patch
from app import create_app


@patch("app.routes.stats.Elasticsearch")
def test_get_stats(mock_es):
    mock_es.return_value.search.return_value = {
        "hits": {"total": {"value": 5000}},
        "aggregations": {
            "by_level": {
                "buckets": [{"key": "INFO", "doc_count": 4206}]
            },
            "by_service": {
                "buckets": [
                    {"key": "catalog-service", "doc_count": 2936}
                ]
            },
            "by_status": {
                "buckets": [{"key": 200, "doc_count": 3737}]
            },
            "average_response_time": {"value": 125.06}
        }
    }

    app = create_app()
    app.config["TESTING"] = True

    response = app.test_client().get("/stats")

    assert response.status_code == 200
    assert response.json["total_logs"] == 5000
    assert response.json["average_response_time_ms"] == 125.06
