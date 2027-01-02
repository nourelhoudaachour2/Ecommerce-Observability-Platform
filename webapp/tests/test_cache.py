import io
from unittest.mock import patch

import fakeredis
import mongomock
import pytest

from app import create_app


@pytest.fixture
def client(tmp_path):
    store = fakeredis.FakeRedis(decode_responses=True)
    app = create_app()
    app.config.update(TESTING=True, UPLOAD_FOLDER=str(tmp_path))
    with patch("app.routes.search.get_redis", return_value=store), \
            patch("app.routes.search.record_history"), \
            patch("app.routes.search.Elasticsearch") as search_es, \
            patch("app.services.ingestion.count_indexed", return_value=1), \
            patch.dict(app.extensions, mongo_db=mongomock.MongoClient().db):
        search_es.return_value.search.return_value = {
            "hits": {"total": {"value": 1}, "hits": []}
        }
        client = app.test_client()
        client.store = store
        yield client


def search(client):
    return client.get("/logs?q=payment").headers["X-Cache"]


def upload(client, content=b"level,service\nERROR,payment-service"):
    return client.post("/upload", data={"file": (io.BytesIO(content), "logs.csv")})


def test_same_search_is_served_by_redis(client):
    assert search(client) == "MISS"
    assert search(client) == "HIT"
    assert client.get("/logs?q=login").headers["X-Cache"] == "MISS"


def test_cached_search_expires_after_five_minutes(client):
    search(client)
    assert 0 < client.store.ttl(client.store.keys("search:*")[0]) <= 300


def test_finished_import_clears_cached_searches_only(client):
    client.store.set("session:abc", "kept")
    search(client)
    response = upload(client)
    assert response.status_code == 201
    status = client.get(f"/files/{response.json['file_id']}/status").json
    assert (status["status"], status["progress"]) == ("success", 100)
    assert client.store.keys("search:*") == []
    assert client.store.get("session:abc") == "kept"
    assert search(client) == "MISS"


def test_refused_upload_keeps_the_cache(client):
    search(client)
    assert upload(client, b"").status_code == 400
    assert search(client) == "HIT"
