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
                    "status_updated_at": now
                },
                "$push": {
                    "status_history": {
                        "status": status,
                        "timestamp": now.isoformat()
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
