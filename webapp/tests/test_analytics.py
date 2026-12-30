from unittest.mock import MagicMock, patch

import requests

from app import create_app


def get(path):
    app = create_app()
    app.config["TESTING"] = True
    return app.test_client().get(path)


def test_analytics_page_embeds_kibana():
    response = get("/analytics")
    html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "<iframe" in html
    assert "nexora-dashboard" in html


def test_every_page_links_to_analytics():
    for path in (
        "/dashboard", "/log-explorer", "/log-simulator", "/upload-files",
        "/search-history-page", "/alerts-page", "/metadata-explorer",
        "/analytics",
    ):
        assert 'href="/analytics"' in get(path).get_data(as_text=True), path


@patch("app.routes.analytics.requests.get")
def test_status_ready(mock_get):
    mock_get.return_value = MagicMock(ok=True)
    assert get("/analytics/status").json == {"kibana": True, "dashboard": True}


@patch("app.routes.analytics.requests.get")
def test_status_dashboard_missing(mock_get):
    mock_get.side_effect = [MagicMock(ok=True), MagicMock(ok=False)]
    assert get("/analytics/status").json == {"kibana": True, "dashboard": False}


@patch("app.routes.analytics.requests.get", side_effect=requests.ConnectionError())
def test_status_kibana_down(mock_get):
    assert get("/analytics/status").json == {"kibana": False, "dashboard": False}
