"""Tests de bout en bout, sur la vraie plateforme : Flask, MongoDB, Redis, Logstash, Elasticsearch.

Lances par GitHub Actions avec ADMIN_EMAIL et ADMIN_PASSWORD du fichier .env.
"""
import json
import os
import time
import uuid

import pytest
import requests

APP = os.getenv("APP_URL", "http://localhost:8000")
ELASTIC = os.getenv("ELASTIC_URL", "http://localhost:9200")
NEW_PASSWORD = "Integration2027"


def wait_for(check, seconds, message):
    limit = time.monotonic() + seconds
    while time.monotonic() < limit:
        try:
            result = check()
            if result:
                return result
        except requests.RequestException:
            pass
        time.sleep(3)
    pytest.fail(message)


def sign_in(email, password):
    """Connexion, puis changement du mot de passe provisoire s'il est demande."""
    session = requests.Session()
    response = session.post(f"{APP}/login", data={"email": email, "password": password})
    assert response.status_code == 200, "Login refused"
    if response.url.endswith("/change-password"):
        response = session.post(response.url, data={
            "current": password, "new": NEW_PASSWORD, "confirm": NEW_PASSWORD,
        })
        assert response.url.endswith("/dashboard")
    return session


@pytest.fixture(scope="module")
def admin():
    wait_for(lambda: requests.get(f"{APP}/health", timeout=5).ok, 180, "The platform did not start")
    return sign_in(os.environ["ADMIN_EMAIL"], os.environ["ADMIN_PASSWORD"])


@pytest.fixture
def uploaded(admin):
    """Un fichier de 3 logs, envoye par l'API puis supprime a la fin du test."""
    word = "integration" + uuid.uuid4().hex[:8]
    logs = [{
        "timestamp": "2027-01-01T10:00:00Z", "level": level, "service": "payment-service",
        "event": "integration_test", "message": f"Payment {word} {level.lower()}",
        "status_code": code,
    } for level, code in (("INFO", 200), ("WARN", 429), ("ERROR", 502))]
    response = admin.post(f"{APP}/upload", files={"file": ("logs.json", json.dumps(logs))})
    assert response.status_code in (201, 202), response.text
    file_id = response.json()["file_id"]
    yield file_id, word
    admin.delete(f"{APP}/files/{file_id}")
    requests.post(
        f"{ELASTIC}/logs-ecommerce/_delete_by_query?refresh=true&conflicts=proceed",
        json={"query": {"term": {"upload_file_id": file_id}}}, timeout=30,
    )


def test_platform_is_healthy(admin):
    services = admin.get(f"{APP}/health").json()["services"]
    assert services == {"elasticsearch": "up", "mongodb": "up", "redis": "up"}


def test_upload_then_search(admin, uploaded):
    file_id, word = uploaded
    wait_for(
        lambda: admin.get(f"{APP}/files/{file_id}/status").json()["status"] == "success",
        240, "Logstash did not index the file",
    )
    in_elasticsearch = requests.post(
        f"{ELASTIC}/logs-ecommerce/_search",
        json={"query": {"term": {"upload_file_id": file_id}}}, timeout=30,
    ).json()["hits"]["hits"]
    assert sorted(hit["_source"]["status_code"] for hit in in_elasticsearch) == [200, 429, 502]

    found = admin.get(f"{APP}/logs", params={"q": word}).json()
    assert found["total"] == 3
    errors = admin.get(f"{APP}/logs", params={"q": word, "level": "ERROR"}).json()
    assert errors["total"] == 1

    history = admin.get(f"{APP}/search-history").json()["history"]
    assert word in [search["query"] for search in history]


def test_create_user_then_login(admin):
    email = f"test-{uuid.uuid4().hex[:8]}@example.com"
    response = admin.post(f"{APP}/api/users", json={
        "email": email, "name": "Integration Test", "role": "viewer", "password": "Temporary1",
    })
    assert response.status_code == 201
    user_id = response.json()["id"]
    try:
        viewer = sign_in(email, "Temporary1")
        assert viewer.get(f"{APP}/logs").status_code == 200
        assert viewer.get(f"{APP}/api/users").status_code == 403
        assert viewer.post(f"{APP}/simulator/batch", json={"count": 1}).status_code == 403
    finally:
        assert admin.delete(f"{APP}/api/users/{user_id}").status_code == 204


def test_visitor_is_refused(admin):
    assert requests.get(f"{APP}/logs").status_code == 401
