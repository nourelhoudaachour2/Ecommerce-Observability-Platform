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


def test_list_alert_events():
    client, db = setup_client()

    db.alert_events.count_documents.return_value = 0
    db.alert_events.find.return_value.sort.return_value.skip.return_value.limit.return_value = []

    response = client.get("/alert-events")

    assert response.status_code == 200
    assert response.json["total"] == 0
    assert response.json["alerts"] == []


def test_alert_event_details():
    client, db = setup_client()
    event_id = ObjectId()

    db.alert_events.find_one.return_value = {
        "_id": event_id,
        "rule_name": "Payment Failure",
        "service": "payment-service",
        "severity": "critical",
        "status": "active"
    }

    response = client.get(f"/alert-events/{event_id}")

    assert response.status_code == 200
    assert response.json["id"] == str(event_id)
    assert response.json["severity"] == "critical"


def test_alert_event_not_found():
    client, db = setup_client()
    db.alert_events.find_one.return_value = None

    response = client.get(f"/alert-events/{ObjectId()}")

    assert response.status_code == 404


def test_resolve_alert_event():
    client, db = setup_client()
    event_id = ObjectId()

    db.alert_events.find_one_and_update.return_value = {
        "_id": event_id,
        "status": "resolved"
    }

    response = client.patch(
        f"/alert-events/{event_id}/status",
        json={"status": "resolved"}
    )

    assert response.status_code == 200
    assert response.json["status"] == "resolved"


def test_acknowledge_alert_event():
    client, db = setup_client()
    event_id = ObjectId()

    db.alert_events.find_one_and_update.return_value = {
        "_id": event_id,
        "status": "acknowledged"
    }

    response = client.patch(
        f"/alert-events/{event_id}/status",
        json={"status": "acknowledged"}
    )

    assert response.status_code == 200
    assert response.json["status"] == "acknowledged"


def test_invalid_alert_event_status():
    client, db = setup_client()

    response = client.patch(
        f"/alert-events/{ObjectId()}/status",
        json={"status": "invalid"}
    )

    assert response.status_code == 400
    db.alert_events.find_one_and_update.assert_not_called()


def test_update_missing_alert_event():
    client, db = setup_client()
    db.alert_events.find_one_and_update.return_value = None

    response = client.patch(
        f"/alert-events/{ObjectId()}/status",
        json={"status": "resolved"}
    )

    assert response.status_code == 404


def test_invalid_alert_severity():
    client, db = setup_client()

    response = client.get("/alert-events?severity=invalid")

    assert response.status_code == 400


def test_invalid_alert_pagination():
    client, db = setup_client()

    response = client.get("/alert-events?page=0")

    assert response.status_code == 400


def test_alert_event_stats():
    client, db = setup_client()

    db.alert_events.aggregate.return_value = [{
        "total": [],
        "by_status": [],
        "by_severity": [],
        "by_service": [],
        "by_rule": [],
        "timeline": [],
        "occurrences": []
    }]

    response = client.get("/alert-events/stats")

    assert response.status_code == 200
    assert response.json["total"] == 0
    assert response.json["active"] == 0
    assert response.json["critical"] == 0
