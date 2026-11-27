from flask import Blueprint, current_app, jsonify, request
from pymongo.errors import PyMongoError
from bson import ObjectId
from datetime import datetime, timezone

bp = Blueprint("alerts", __name__)

ALLOWED_FIELDS = {"name", "description", "condition", "enabled"}


@bp.route("/alerts", methods=["POST"])
def create_alert():
    """
    Create a new alert
    ---
    tags:
      - Alerts
    summary: Create an alert rule
    consumes:
      - application/json
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - name
            - condition
          properties:
            name:
              type: string
              example: High Error Rate
            description:
              type: string
              example: Monitor payment errors
            condition:
              type: object
              example:
                level: ERROR
                service: payment-service
            enabled:
              type: boolean
              default: true
    responses:
      201:
        description: Alert created successfully
      400:
        description: Invalid request data
      503:
        description: Database unavailable
    """
    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify(error="A JSON object is required"), 400

    if not isinstance(data.get("name"), str) or not data["name"].strip():
        return jsonify(error="Alert name is required"), 400

    if not isinstance(data.get("condition"), dict):
        return jsonify(error="Condition must be an object"), 400

    if "description" in data and not isinstance(data["description"], str):
        return jsonify(error="description must be a string"), 400

    if "enabled" in data and type(data["enabled"]) is not bool:
        return jsonify(error="enabled must be a boolean"), 400

    now = datetime.now(timezone.utc)

    alert = {
        "name": data["name"].strip(),
        "description": data.get("description", ""),
        "condition": data["condition"],
        "enabled": data.get("enabled", True),
        "created_at": now,
        "updated_at": now
    }

    try:
        db = current_app.extensions["mongo_db"]
        result = db.alerts.insert_one(alert)

        alert["id"] = str(result.inserted_id)
        alert.pop("_id", None)
        alert["created_at"] = alert["created_at"].isoformat()
        alert["updated_at"] = alert["updated_at"].isoformat()

        return jsonify(alert), 201

    except PyMongoError:
        current_app.logger.exception("Create alert failed")
        return jsonify(error="Database unavailable"), 503


@bp.route("/alerts", methods=["GET"])
def list_alerts():
    """
    List all alerts
    ---
    tags:
      - Alerts
    summary: Retrieve all alert rules
    responses:
      200:
        description: Alerts retrieved successfully
      503:
        description: Database unavailable
    """
    try:
        db = current_app.extensions["mongo_db"]

        alerts = list(
            db.alerts.find().sort("created_at", -1)
        )

        for alert in alerts:
            alert["id"] = str(alert.pop("_id"))

            for field in ("created_at", "updated_at"):
                if alert.get(field):
                    alert[field] = alert[field].isoformat()

        return jsonify(
            count=len(alerts),
            alerts=alerts
        ), 200

    except PyMongoError:
        current_app.logger.exception("List alerts failed")
        return jsonify(error="Database unavailable"), 503


@bp.route("/alerts/<alert_id>", methods=["PUT"])
def update_alert(alert_id):
    """
    Update an alert
    ---
    tags:
      - Alerts
    summary: Update an existing alert
    consumes:
      - application/json
    parameters:
      - name: alert_id
        in: path
        required: true
        type: string
      - in: body
        name: body
        required: true
        schema:
          type: object
          properties:
            name:
              type: string
            description:
              type: string
            condition:
              type: object
            enabled:
              type: boolean
    responses:
      200:
        description: Alert updated successfully
      400:
        description: Invalid data
      404:
        description: Alert not found
      503:
        description: Database unavailable
    """
    if not ObjectId.is_valid(alert_id):
        return jsonify(error="Alert not found"), 404

    data = request.get_json(silent=True)

    if not isinstance(data, dict) or not data:
        return jsonify(error="A non-empty JSON object is required"), 400

    if not set(data).issubset(ALLOWED_FIELDS):
        return jsonify(error="Unsupported alert fields"), 400

    if "name" in data:
        if not isinstance(data["name"], str) or not data["name"].strip():
            return jsonify(error="Invalid alert name"), 400
        data["name"] = data["name"].strip()

    if "description" in data and not isinstance(data["description"], str):
        return jsonify(error="description must be a string"), 400

    if "condition" in data and not isinstance(data["condition"], dict):
        return jsonify(error="Condition must be an object"), 400

    if "enabled" in data and type(data["enabled"]) is not bool:
        return jsonify(error="enabled must be a boolean"), 400

    data["updated_at"] = datetime.now(timezone.utc)

    try:
        db = current_app.extensions["mongo_db"]

        result = db.alerts.update_one(
            {"_id": ObjectId(alert_id)},
            {"$set": data}
        )

        if result.matched_count == 0:
            return jsonify(error="Alert not found"), 404

        return jsonify(message="Alert updated successfully"), 200

    except PyMongoError:
        current_app.logger.exception("Update alert failed")
        return jsonify(error="Database unavailable"), 503


@bp.route("/alerts/<alert_id>", methods=["DELETE"])
def delete_alert(alert_id):
    """
    Delete an alert
    ---
    tags:
      - Alerts
    summary: Delete an existing alert
    parameters:
      - name: alert_id
        in: path
        required: true
        type: string
    responses:
      204:
        description: Alert deleted successfully
      404:
        description: Alert not found
      503:
        description: Database unavailable
    """
    if not ObjectId.is_valid(alert_id):
        return jsonify(error="Alert not found"), 404

    try:
        db = current_app.extensions["mongo_db"]

        result = db.alerts.delete_one(
            {"_id": ObjectId(alert_id)}
        )

        if result.deleted_count == 0:
            return jsonify(error="Alert not found"), 404

        return "", 204

    except PyMongoError:
        current_app.logger.exception("Delete alert failed")
        return jsonify(error="Database unavailable"), 503
