import io
import json
import pytest

from app import create_app


@pytest.fixture
def client(tmp_path):
    app = create_app()
    app.config.update(
        TESTING=True,
        UPLOAD_FOLDER=str(tmp_path),
    )
    with app.test_client() as client:
        yield client


def test_upload_valid_csv(client):
    data = {
        "file": (io.BytesIO(
            b"timestamp,level,service\n2026-11-27,INFO,auth"
        ), "logs.csv")
    }
    response = client.post(
        "/upload", data=data, content_type="multipart/form-data"
    )
    assert response.status_code == 201
    assert response.json["format"] == "csv"
    assert response.json["preview_count"] == 1


def test_upload_valid_json(client):
    content = json.dumps([{"level": "INFO", "service": "auth"}])
    data = {"file": (io.BytesIO(content.encode()), "logs.json")}
    response = client.post(
        "/upload", data=data, content_type="multipart/form-data"
    )
    assert response.status_code == 201
    assert response.json["format"] == "json"


def test_missing_file(client):
    response = client.post("/upload")
    assert response.status_code == 400


def test_empty_file(client):
    data = {"file": (io.BytesIO(b""), "empty.csv")}
    response = client.post(
        "/upload", data=data, content_type="multipart/form-data"
    )
    assert response.status_code == 400


def test_unsupported_format(client):
    data = {"file": (io.BytesIO(b"test"), "file.pdf")}
    response = client.post(
        "/upload", data=data, content_type="multipart/form-data"
    )
    assert response.status_code == 415


def test_upload_valid_txt(client):
    content = b"Payment accepted\nPayment declined\n"
    data = {"file": (io.BytesIO(content), "logs.txt")}

    response = client.post(
        "/upload", data=data, content_type="multipart/form-data"
    )

    assert response.status_code == 201
    assert response.json["format"] == "txt"
    assert response.json["preview_count"] == 2


def test_upload_xml_rejected(client):
    data = {"file": (io.BytesIO(b"<logs></logs>"), "logs.xml")}

    response = client.post(
        "/upload", data=data, content_type="multipart/form-data"
    )

    assert response.status_code == 415


def test_invalid_json(client):
    data = {"file": (io.BytesIO(b"{invalid}"), "invalid.json")}
    response = client.post(
        "/upload", data=data, content_type="multipart/form-data"
    )
    assert response.status_code == 400


def test_malformed_csv(client):
    content = b"timestamp,level,service\n2026-11-27,INFO\n"
    data = {"file": (io.BytesIO(content), "malformed.csv")}

    response = client.post(
        "/upload",
        data=data,
        content_type="multipart/form-data",
    )

    assert response.status_code == 400
