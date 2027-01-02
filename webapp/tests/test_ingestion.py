import io
import json
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import mongomock
import pytest

from app import create_app
from app.services.ingestion import follow, incoming_path

CSV = b"timestamp,level,service,message\n" + b"".join(
    b"2026-12-30T10:00:%02dZ,info,cart-service,Item %d\n" % (i, i) for i in range(12)
)


@pytest.fixture
def client(tmp_path):
    app = create_app()
    app.config["UPLOAD_FOLDER"] = str(tmp_path)
    with patch.dict(app.extensions, mongo_db=mongomock.MongoClient().db), \
            patch("app.routes.files.refresh_search_results") as refresh, \
            patch("app.services.ingestion.count_indexed", return_value=0) as count:
        client = app.test_client()
        client.db, client.folder = app.extensions["mongo_db"], tmp_path
        client.refresh, client.count = refresh, count
        yield client


def post(client, url, content=CSV, name="logs.csv"):
    return client.post(url, data={"file": (io.BytesIO(content), name)})


def test_preview_shows_ten_logs_and_saves_nothing(client):
    data = post(client, "/upload/preview").json
    assert (data["records_count"], len(data["preview"])) == (12, 10)
    assert data["columns"] == ["timestamp", "level", "service", "message", "event"]
    assert client.db.uploads.count_documents({}) == 0
    assert list(client.folder.iterdir()) == []


@pytest.mark.parametrize("content, name, code", [
    (b"", "a.csv", 400), (b"x", "a.pdf", 415), (b"{no", "a.json", 400),
    (b"level,service\nINFO\n", "a.csv", 400), (b"timestamp\nhier\n", "a.csv", 400),
    (b"status_code\nabc\n", "a.csv", 400), (b"\xff\xfe\xff", "a.txt", 400),
])
def test_invalid_file_is_refused_by_both_routes(client, content, name, code):
    for url in ("/upload/preview", "/upload"):
        response = post(client, url, content, name)
        assert response.status_code == code and response.json["error"]
    assert client.db.uploads.count_documents({}) == 0


def test_upload_writes_one_line_per_log_for_logstash(client):
    data = post(client, "/upload").json
    path = incoming_path(client.folder, data["file_id"])
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    assert [line["upload_position"] for line in lines] == list(range(12))
    assert lines[3]["level"] == "INFO" and lines[3]["upload_file_id"] == data["file_id"]
    assert lines[3]["timestamp"] == "2026-12-30T10:00:03+00:00"
    assert [p.suffix for p in path.parent.iterdir()] == [".json"]


@pytest.mark.parametrize("value, expected", [
    ("2026-12-30", "2026-12-30T00:00:00+00:00"),
    ("2026-12-30T11:00:00+01:00", "2026-12-30T10:00:00+00:00"),
    (1767225600, "2026-01-01T00:00:00+00:00"), (1767225600000, "2026-01-01T00:00:00+00:00"),
])
def test_dates_are_converted_to_utc(client, value, expected):
    content = json.dumps({"timestamp": value, "message": "x"}).encode()
    data = post(client, "/upload/preview", content, "a.json").json
    assert data["preview"][0]["timestamp"] == expected


def test_progress_until_success(client):
    file_id = post(client, "/upload").json["file_id"]
    url = f"/files/{file_id}/status"
    assert client.get(url).json["status"] == "processing"
    client.count.return_value = 6
    assert client.get(url).json["progress"] == 50
    client.refresh.assert_not_called()
    client.count.return_value = 12
    assert client.get(url).json["status"] == "success"
    client.refresh.assert_called_once()
    assert incoming_path(client.folder, file_id).stat().st_size == 0
    listed = client.get("/files").json["files"][0]
    assert (listed["status"], listed["indexed_count"]) == ("success", 12)
    assert "progress_at" not in listed


@pytest.mark.parametrize("indexed, minutes, expected", [
    (0, 1, "processing"), (0, 4, "failed"), (5, 2, "partial"),
])
def test_import_that_stops(tmp_path, indexed, minutes, expected):
    db, now = mongomock.MongoClient().db, datetime.now(timezone.utc)
    record = {"file_id": "a", "status": "processing", "records_count": 12,
              "indexed_count": indexed, "uploaded_at": now, "progress_at": now}
    db.uploads.insert_one(dict(record))
    with patch("app.services.ingestion.count_indexed", return_value=indexed):
        follow(record, db, "", tmp_path, now=now + timedelta(minutes=minutes))
    assert db.uploads.find_one()["status"] == expected


def test_unknown_file(client):
    assert client.get("/files/other/status").status_code == 404


def test_list_works_without_elasticsearch(client):
    from elasticsearch import ConnectionError
    post(client, "/upload")
    client.count.side_effect = ConnectionError("down")
    assert client.get("/files").json["count"] == 1
