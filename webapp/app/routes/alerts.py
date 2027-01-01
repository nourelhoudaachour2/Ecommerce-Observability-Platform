from flask import Blueprint, current_app, jsonify, request
from pymongo.errors import PyMongoError
from bson import ObjectId
from datetime import datetime, timedelta, timezone

from flask_login import current_user

from ..es_errors import ElasticsearchException
from ..services.alert_engine import preview_rule, validate_condition
from ..services.alert_notifier import NotificationError, discord_ready, send_test

bp = Blueprint("alerts", __name__)

ALLOWED_FIELDS = {"name", "description", "condition", "enabled"}
SNOOZE_MINUTES = (0, 60, 240, 1440)  # 0 : reveiller l'alerte


def condition_error(condition):
    """Message si la condition est refusee par le moteur d'alertes, sinon None."""
    try:
        validate_condition(condition)
    except ValueError as error:
        return str(error)
    return None


def author():
    return getattr(current_user, "name", None) or "Unknown"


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

    error = condition_error(data.get("condition"))
    if error:
        return jsonify(error=error), 400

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

    error = condition_error(data["condition"]) if "condition" in data else None
    if error:
        return jsonify(error=error), 400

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


def serialize_alert_event(event):
    event["id"] = str(event.pop("_id"))

    for field, value in event.items():
        if isinstance(value, datetime):
            event[field] = value.isoformat()

    return event


@bp.route("/alerts/evaluate", methods=["POST"])
def evaluate_alert_rules():
    """
    Evaluate alert rules
    ---
    tags:
      - Alerts
    summary: Generate alerts from Elasticsearch logs
    responses:
      200:
        description: Evaluation completed
      503:
        description: Alert engine unavailable
    """
    from app.services.alert_engine import evaluate_alerts

    try:
        result = evaluate_alerts(
            current_app.config["ES_URL"],
            current_app.extensions["mongo_db"]
        )

        return jsonify(result), 200

    except Exception:
        current_app.logger.exception(
            "Alert evaluation failed"
        )
        return jsonify(
            error="Alert engine unavailable"
        ), 503


@bp.route("/alert-events", methods=["GET"])
def list_alert_events():
    """
    Retrieve generated alerts
    ---
    tags:
      - Alerts
    summary: List and filter generated alerts
    parameters:
      - name: severity
        in: query
        type: string
        enum: [critical, high, warning, info]
      - name: status
        in: query
        type: string
        enum: [active, acknowledged, resolved]
      - name: service
        in: query
        type: string
      - name: q
        in: query
        type: string
      - name: page
        in: query
        type: integer
        default: 1
      - name: per_page
        in: query
        type: integer
        default: 20
    responses:
      200:
        description: Alerts retrieved successfully
      400:
        description: Invalid parameters
      503:
        description: Database unavailable
    """
    import re

    try:
        page = int(request.args.get("page", 1))
        per_page = int(request.args.get("per_page", 20))
    except ValueError:
        return jsonify(error="Invalid pagination"), 400

    if page < 1 or not 1 <= per_page <= 100:
        return jsonify(error="Invalid pagination"), 400

    filters = {}

    severity = request.args.get("severity")
    status = request.args.get("status")
    service = request.args.get("service")
    query = request.args.get("q", "").strip()

    if severity:
        if severity not in {
            "critical", "high", "warning", "info"
        }:
            return jsonify(error="Invalid severity"), 400
        filters["severity"] = severity

    if status:
        if status not in {
            "active", "acknowledged", "resolved"
        }:
            return jsonify(error="Invalid status"), 400
        filters["status"] = status

    if service:
        filters["service"] = service

    if query:
        if len(query) > 200:
            return jsonify(error="Query too long"), 400

        # Fuzzy search applies ONLY to message and service.
        import difflib

        query_terms = re.findall(
            r"[A-Za-z0-9_]+",
            query.lower()
        )

        if not query_terms:
            return jsonify(error="Invalid search query"), 400

        def matches_alert(event):
            searchable = " ".join([
                str(event.get("message", "")),
                str(event.get("service", ""))
            ]).lower()

            words = re.findall(r"[A-Za-z0-9_]+", searchable)

            for term in query_terms:
                threshold = (
                    1.0 if len(term) <= 2
                    else 0.78 if len(term) <= 4
                    else 0.72
                )

                best = max(
                    (
                        1.0 if term in word else
                        difflib.SequenceMatcher(
                            None, term, word
                        ).ratio()
                    )
                    for word in words
                ) if words else 0

                if best < threshold:
                    return False

            return True

    try:
        collection = current_app.extensions[
            "mongo_db"
        ].alert_events

        cursor = collection.find(filters).sort(
            [("last_seen", -1), ("_id", -1)]
        )

        suggestion = None

        if query:
            candidates = list(cursor)

            vocabulary = set()

            for event in candidates:
                text = " ".join([
                    str(event.get("message", "")),
                    str(event.get("service", ""))
                ]).lower()

                vocabulary.update(
                    re.findall(r"[a-z0-9_]+", text)
                )

            corrected_terms = []

            for term in query_terms:
                if term in vocabulary:
                    corrected_terms.append(term)
                    continue

                matches = difflib.get_close_matches(
                    term,
                    vocabulary,
                    n=1,
                    cutoff=0.65
                )

                corrected_terms.append(
                    matches[0] if matches else term
                )

            corrected_query = " ".join(corrected_terms)

            if corrected_query.lower() != query.lower():
                suggestion = corrected_query

            # Match using corrected terms, not the original typo.
            original_terms = query_terms
            query_terms = corrected_terms

            matching_events = [
                event for event in candidates
                if matches_alert(event)
            ]

            query_terms = original_terms

            total = len(matching_events)

            start = (page - 1) * per_page
            events = matching_events[start:start + per_page]

        else:
            total = collection.count_documents(filters)

            events = list(
                cursor.skip((page - 1) * per_page)
                .limit(per_page)
            )

        return jsonify(
            total=total,
            page=page,
            per_page=per_page,
            total_pages=(total + per_page - 1) // per_page,
            suggestion=suggestion,
            alerts=[
                serialize_alert_event(event)
                for event in events
            ]
        ), 200

    except PyMongoError:
        current_app.logger.exception(
            "List alert events failed"
        )
        return jsonify(error="Database unavailable"), 503


@bp.route("/alert-events/<event_id>", methods=["GET"])
def get_alert_event(event_id):
    """
    Retrieve alert details
    ---
    tags:
      - Alerts
    parameters:
      - name: event_id
        in: path
        required: true
        type: string
    responses:
      200:
        description: Alert details
      404:
        description: Alert not found
      503:
        description: Database unavailable
    """
    if not ObjectId.is_valid(event_id):
        return jsonify(error="Alert not found"), 404

    try:
        event = current_app.extensions[
            "mongo_db"
        ].alert_events.find_one({
            "_id": ObjectId(event_id)
        })

        if not event:
            return jsonify(error="Alert not found"), 404

        return jsonify(
            serialize_alert_event(event)
        ), 200

    except PyMongoError:
        return jsonify(error="Database unavailable"), 503


@bp.route(
    "/alert-events/<event_id>/status",
    methods=["PATCH"]
)
def update_alert_event_status(event_id):
    """
    Update alert lifecycle status
    ---
    tags:
      - Alerts
    consumes:
      - application/json
    parameters:
      - name: event_id
        in: path
        required: true
        type: string
      - name: body
        in: body
        required: true
        schema:
          type: object
          required:
            - status
          properties:
            status:
              type: string
              enum: [active, acknowledged, resolved]
    responses:
      200:
        description: Status updated
      400:
        description: Invalid status
      404:
        description: Alert not found
      503:
        description: Database unavailable
    """
    if not ObjectId.is_valid(event_id):
        return jsonify(error="Alert not found"), 404

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify(error="Invalid JSON body"), 400

    status = data.get("status")

    if status not in (
        "active", "acknowledged", "resolved"
    ):
        return jsonify(error="Invalid status"), 400

    now = datetime.now(timezone.utc)

    try:
        from pymongo import ReturnDocument

        event = current_app.extensions[
            "mongo_db"
        ].alert_events.find_one_and_update(
            {"_id": ObjectId(event_id)},
            {
                "$set": {
                    "status": status,
                    "status_updated_at": now,
                    "snoozed_until": None
                },
                "$push": {
                    "status_history": {
                        "status": status,
                        "timestamp": now.isoformat(),
                        "by": author()
                    }
                }
            },
            return_document=ReturnDocument.AFTER
        )

        if not event:
            return jsonify(error="Alert not found"), 404

        return jsonify(
            serialize_alert_event(event)
        ), 200

    except PyMongoError:
        return jsonify(error="Database unavailable"), 503


@bp.route("/alert-events/stats", methods=["GET"])
def alert_event_statistics():
    """
    Retrieve alert statistics
    ---
    tags:
      - Alerts
    summary: Alert dashboard analytics
    responses:
      200:
        description: Statistics retrieved
      503:
        description: Database unavailable
    """
    try:
        collection = current_app.extensions[
            "mongo_db"
        ].alert_events

        result = list(collection.aggregate([
            {
                "$facet": {
                    "total": [
                        {"$count": "count"}
                    ],
                    "by_status": [
                        {
                            "$group": {
                                "_id": "$status",
                                "count": {"$sum": 1}
                            }
                        }
                    ],
                    "by_severity": [
                        {
                            "$group": {
                                "_id": "$severity",
                                "count": {"$sum": 1}
                            }
                        }
                    ],
                    "by_service": [
                        {
                            "$group": {
                                "_id": "$service",
                                "count": {"$sum": 1}
                            }
                        },
                        {"$sort": {"count": -1}}
                    ],
                    "by_rule": [
                        {
                            "$group": {
                                "_id": "$rule_name",
                                "count": {"$sum": 1}
                            }
                        },
                        {"$sort": {"count": -1}}
                    ],
                    "timeline": [
                        {
                            "$group": {
                                "_id": {
                                    "date": {
                                        "$dateToString": {
                                            "format": "%Y-%m-%d",
                                            "date": "$window_start"
                                        }
                                    },
                                    "severity": "$severity"
                                },
                                "count": {"$sum": 1}
                            }
                        },
                        {"$sort": {"_id.date": 1}}
                    ],
                    "resolution": [
                        {"$match": {
                            "status": "resolved",
                            "status_updated_at": {"$type": "date"}
                        }},
                        {
                            "$group": {
                                "_id": None,
                                "milliseconds": {"$avg": {"$subtract": [
                                    "$status_updated_at", "$created_at"
                                ]}}
                            }
                        }
                    ],
                    "occurrences": [
                        {
                            "$group": {
                                "_id": None,
                                "count": {
                                    "$sum": "$occurrences"
                                }
                            }
                        }
                    ]
                }
            }
        ]))[0]

        # Sans alerte resolue, il n'y a pas de duree moyenne
        resolution = (result.get("resolution") or [{}])[0].get("milliseconds")

        statuses = {
            item["_id"]: item["count"]
            for item in result["by_status"]
        }

        severities = {
            item["_id"]: item["count"]
            for item in result["by_severity"]
        }

        return jsonify(
            total=result["total"][0]["count"]
            if result["total"] else 0,
            active=statuses.get("active", 0),
            acknowledged=statuses.get("acknowledged", 0),
            resolved=statuses.get("resolved", 0),
            critical=severities.get("critical", 0),
            high=severities.get("high", 0),
            warning=severities.get("warning", 0),
            info=severities.get("info", 0),
            by_status=result["by_status"],
            by_severity=result["by_severity"],
            by_service=result["by_service"],
            by_rule=result["by_rule"],
            timeline=result["timeline"],
            mean_resolution_minutes=(
                round(resolution / 60000) if resolution is not None else None
            ),
            total_occurrences=(
                result["occurrences"][0]["count"]
                if result["occurrences"] else 0
            )
        ), 200

    except PyMongoError:
        current_app.logger.exception(
            "Alert statistics failed"
        )
        return jsonify(error="Database unavailable"), 503


@bp.route("/alerts/test", methods=["POST"])
def test_alert_rule():
    """
    Try a rule
    ---
    tags:
      - Alerts
    summary: Alerts that a rule would have created over the last 7 days. Nothing is saved
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required: [condition]
          properties:
            condition:
              type: object
              example:
                type: pattern
                pattern: timeout
                threshold: 3
                window_minutes: 60
                severity: high
    responses:
      200:
        description: Number of alerts and the 5 most recent ones
      400:
        description: Invalid condition
      503:
        description: Elasticsearch unavailable
    """
    data = request.get_json(silent=True)
    condition = data.get("condition") if isinstance(data, dict) else None
    error = condition_error(condition)
    if error:
        return jsonify(error=error), 400
    try:
        alerts, logs = preview_rule(current_app.config["ES_URL"], condition)
    except ElasticsearchException:
        current_app.logger.exception("Rule test failed")
        return jsonify(error="Elasticsearch unavailable"), 503
    return jsonify(
        alerts=len(alerts), logs_analyzed=logs, days=7,
        examples=[{
            "service": a["service"], "observed_value": a["observed_value"], "unit": a["unit"],
            "last_seen": a["last_seen"].isoformat(),
        } for a in alerts[:5]],
    ), 200


@bp.route("/alerts/notifications", methods=["GET"])
def notification_settings():
    """
    Get notification settings
    ---
    tags:
      - Alerts
    summary: Whether Discord is configured, and the minimum severity. The address stays secret
    responses:
      200:
        description: Notification settings
    """
    return jsonify(
        discord=discord_ready(current_app.config),
        min_severity=current_app.config["NOTIFY_MIN_SEVERITY"],
    ), 200


@bp.route("/alerts/notifications/test", methods=["POST"])
def test_notification():
    """
    Send a test message to Discord
    ---
    tags:
      - Alerts
    summary: Send a test message to Discord
    responses:
      200:
        description: Message sent
      400:
        description: Discord is not configured
      502:
        description: Discord refused the message or did not answer
    """
    if not discord_ready(current_app.config):
        return jsonify(error="Discord is not configured."), 400
    try:
        send_test(current_app.config, author())
    except NotificationError as error:
        return jsonify(error=str(error)), 502
    return jsonify(message="Test message sent to Discord"), 200


def change_event(event_id, update):
    """Modifie une alerte et la renvoie, ou renvoie l'erreur."""
    from pymongo import ReturnDocument

    if not ObjectId.is_valid(event_id):
        return jsonify(error="Alert not found"), 404
    try:
        event = current_app.extensions["mongo_db"].alert_events.find_one_and_update(
            {"_id": ObjectId(event_id)}, update, return_document=ReturnDocument.AFTER
        )
    except PyMongoError:
        current_app.logger.exception("Alert update failed")
        return jsonify(error="Database unavailable"), 503
    if not event:
        return jsonify(error="Alert not found"), 404
    return jsonify(serialize_alert_event(event)), 200


@bp.route("/alert-events/<event_id>/snooze", methods=["POST"])
def snooze_alert_event(event_id):
    """
    Snooze an alert
    ---
    tags:
      - Alerts
    summary: Pause an alert, without notification or escalation until it wakes up
    parameters:
      - in: path
        name: event_id
        type: string
        required: true
      - in: body
        name: body
        required: true
        schema:
          type: object
          required: [minutes]
          properties:
            minutes:
              type: integer
              enum: [0, 60, 240, 1440]
              description: 0 wakes the alert up
    responses:
      200:
        description: Alert updated
      400:
        description: Invalid duration
      404:
        description: Alert not found
      503:
        description: Database unavailable
    """
    data = request.get_json(silent=True)
    minutes = data.get("minutes") if isinstance(data, dict) else None
    if type(minutes) is not int or minutes not in SNOOZE_MINUTES:
        return jsonify(error="Choose 1 hour, 4 hours or 24 hours."), 400
    now = datetime.now(timezone.utc)
    return change_event(event_id, {
        "$set": {"snoozed_until": now + timedelta(minutes=minutes) if minutes else None},
        "$push": {"status_history": {
            "status": f"snoozed for {minutes // 60} h" if minutes else "woken up",
            "timestamp": now.isoformat(), "by": author(),
        }},
    })


@bp.route("/alert-events/<event_id>/comments", methods=["POST"])
def comment_alert_event(event_id):
    """
    Comment an alert
    ---
    tags:
      - Alerts
    summary: Add a comment to an alert
    parameters:
      - in: path
        name: event_id
        type: string
        required: true
      - in: body
        name: body
        required: true
        schema:
          type: object
          required: [text]
          properties:
            text:
              type: string
              example: The payment gateway was restarted
    responses:
      200:
        description: Comment added
      400:
        description: Empty or too long comment
      404:
        description: Alert not found
      503:
        description: Database unavailable
    """
    data = request.get_json(silent=True)
    text = data.get("text") if isinstance(data, dict) else None
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 1000:
        return jsonify(error="Write a comment of 1000 characters at most."), 400
    return change_event(event_id, {"$push": {"comments": {
        "text": text.strip(), "by": author(),
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }}})
