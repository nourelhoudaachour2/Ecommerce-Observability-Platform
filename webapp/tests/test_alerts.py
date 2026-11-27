from unittest.mock import MagicMock
from bson import ObjectId
from app import create_app


def setup_client():
    app = create_app()
    app.config["TESTING"] = True

    mock_db = MagicMock()
    app.extensions["mongo_db"] = mock_db

    return app.test_client(), mock_db


def test_create_alert():
    client, db = setup_client()
    db.alerts.insert_one.return_value.inserted_id = ObjectId()

    response = client.post("/alerts", json={
        "name": "High Error Rate",
        "description": "Monitor errors",
        "condition": {"level": "ERROR"},
        "enabled": True
    })

    assert response.status_code == 201
    assert response.json["name"] == "High Error Rate"


def test_list_alerts():
    client, db = setup_client()
    db.alerts.find.return_value.sort.return_value = []

    response = client.get("/alerts")

    assert response.status_code == 200
    assert response.json["count"] == 0


def test_update_alert():
    client, db = setup_client()
    alert_id = str(ObjectId())
    db.alerts.update_one.return_value.matched_count = 1

    response = client.put(
        f"/alerts/{alert_id}",
        json={"enabled": False}
    )

    assert response.status_code == 200
    assert response.json["message"] == "Alert updated successfully"


def test_delete_alert():
    client, db = setup_client()
    alert_id = str(ObjectId())
    db.alerts.delete_one.return_value.deleted_count = 1

    response = client.delete(f"/alerts/{alert_id}")

    assert response.status_code == 204


def test_delete_alert_not_found():
    client, db = setup_client()
    alert_id = str(ObjectId())
    db.alerts.delete_one.return_value.deleted_count = 0

    response = client.delete(f"/alerts/{alert_id}")

    assert response.status_code == 404


def test_create_alert_invalid_data():
    client, db = setup_client()

    response = client.post("/alerts", json={
        "description": "Missing name"
    })

    assert response.status_code == 400
