"""Version 1 de l'API, page 404, pied de page et menu sur telephone."""
from unittest.mock import patch

import mongomock
import pytest

from app import create_app

BROWSER = {"Accept": "text/html,application/xhtml+xml"}
PAGES = (
    "/dashboard", "/log-explorer", "/log-simulator", "/upload-files", "/search-history-page",
    "/alerts-page", "/analytics", "/machine-learning", "/metadata-explorer", "/users",
)


@pytest.fixture
def client():
    app = create_app()
    with patch.dict(app.extensions, mongo_db=mongomock.MongoClient().db):
        yield app.test_client()


@pytest.mark.parametrize("new, old", [
    ("/api/v1/files", "/files"), ("/api/v1/anomalies?page=1", "/api/anomalies?page=1"),
    ("/api/v1/files/none", "/files/none"), ("/api/v1/logs?sort=x", "/logs?sort=x"),
])
def test_version_1_gives_the_same_answer(client, new, old):
    first, second = client.get(new), client.get(old)
    assert (first.status_code, first.json) == (second.status_code, second.json)
    assert first.status_code != 404 or first.json["error"] == "File not found"


def test_version_1_covers_only_the_api(client):
    assert client.get("/api/v1/upload-files").status_code == 404
    assert client.get("/api/v1/other").json == {"error": "Not found"}
    assert client.put("/api/v1/files").status_code == 405


def test_version_1_requires_login(auth_app, monkeypatch):
    from test_dashboards import auth_access_error
    monkeypatch.setattr("app.services.auth.access_error", auth_access_error)
    assert auth_app.test_client().get("/api/v1/logs").status_code == 401


def test_not_found_page(client):
    page = client.get("/nowhere", headers=BROWSER)
    assert page.status_code == 404 and b"Page not found" in page.data
    assert client.get("/nowhere").json == {"error": "Not found"}


@pytest.mark.parametrize("path", PAGES)
def test_footer_and_mobile_menu_on_every_page(client, path):
    page = client.get(path).data
    assert page.count(b'class="page-footer"') == 1
    assert page.count(b'id="menuButton"') == 1


def test_home_address_opens_the_dashboard():
    client = create_app().test_client()
    page = client.get("/", headers={"Accept": "text/html"})
    assert page.status_code == 302
    assert page.location.endswith("/dashboard")
    assert client.get("/").json["status"] == "running"
