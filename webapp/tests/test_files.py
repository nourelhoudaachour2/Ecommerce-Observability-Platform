import pytest
from unittest.mock import MagicMock
from app import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app()
    app.config["TESTING"] = True
    app.config["UPLOAD_FOLDER"] = str(tmp_path)
    mock_db = MagicMock()
    app.extensions["mongo_db"] = mock_db

    mock_db.uploads.find.return_value.sort.return_value = [
        {
            "file_id": "test-123",
            "filename": "logs.csv",
            "format": "csv",
            "size_bytes": 245,
            "columns": ["timestamp", "level"],
            "status": "uploaded",
        }
    ]

    mock_db.uploads.find_one.return_value = {
        "file_id": "test-123",
        "filename": "logs.csv",
        "format": "csv",
        "size_bytes": 245,
        "columns": ["timestamp", "level"],
        "status": "uploaded",
    }

    with app.test_client() as test_client:
        yield test_client, mock_db


def test_list_files(client):
    test_client, db = client

    response = test_client.get("/files")

    assert response.status_code == 200
    assert response.json["count"] == 1
    assert response.json["files"][0]["file_id"] == "test-123"


def test_get_file(client):
    test_client, db = client

    response = test_client.get("/files/test-123")

    assert response.status_code == 200
    assert response.json["file_id"] == "test-123"


def test_file_not_found(client):
    test_client, db = client
    db.uploads.find_one.return_value = None

    response = test_client.get("/files/unknown-id")

    assert response.status_code == 404
    assert response.json["error"] == "File not found"


def test_delete_file(client):
    test_client, db = client

    from pathlib import Path

    upload_dir = Path(test_client.application.config["UPLOAD_FOLDER"])
    stored_file = upload_dir / "test-123.csv"
    stored_file.write_text("timestamp,level\n2026-11-27,INFO\n")

    response = test_client.delete("/files/test-123")

    assert response.status_code == 204
    assert not stored_file.exists()
    db.uploads.delete_one.assert_called_once_with(
        {"file_id": "test-123"}
    )


def test_delete_file_not_found(client):
    test_client, db = client
    db.uploads.find_one.return_value = None

    response = test_client.delete("/files/unknown-id")

    assert response.status_code == 404
    assert response.json["error"] == "File not found"
