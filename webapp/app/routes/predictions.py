"""Groupes de messages et prediction des erreurs, calcules par le service ml-worker."""
from datetime import datetime, timezone

from flask import Blueprint, current_app, jsonify, request
from pymongo.errors import PyMongoError

bp = Blueprint("predictions", __name__)


def with_dates(value):
    """Dates MongoDB (UTC sans fuseau) -> texte ISO, a tous les niveaux du document."""
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc).isoformat()
    if isinstance(value, dict):
        return {k: with_dates(v) for k, v in value.items() if k != "_id"}
    if isinstance(value, list):
        return [with_dates(v) for v in value]
    return value


@bp.route("/api/log-patterns", methods=["GET"])
def list_patterns():
    """
    List message groups
    ---
    tags:
      - Machine Learning
    summary: Similar log messages grouped together, with new message types
    parameters:
      - in: query
        name: new
        type: boolean
        default: false
        description: Only groups that contain a message first seen in the last 7 days
    responses:
      200:
        description: Groups, largest first. novelty goes from 0 (known) to 1 (never seen)
      503:
        description: MongoDB unavailable
    """
    try:
        documents = list(
            current_app.extensions["mongo_db"]["log_patterns"].find().sort("count", -1)
        )
    except PyMongoError:
        current_app.logger.exception("Message groups retrieval failed")
        return jsonify(error="MongoDB unavailable"), 503

    groups = {}
    for document in documents:
        group = groups.setdefault(document["group"], {
            "name": document["group_name"], "count": 0, "errors": 0, "new": 0, "messages": []
        })
        group["count"] += document["count"]
        group["errors"] += document["errors"]
        group["new"] += document["is_new"]
        group["messages"].append({
            k: v for k, v in with_dates(document).items() if k not in ("group", "group_name")
        })
    result = sorted(groups.values(), key=lambda g: -g["count"])
    if request.args.get("new", "").lower() in ("true", "1"):
        result = [g for g in result if g["new"]]
    return jsonify(total=len(result), messages=len(documents), groups=result), 200


@bp.route("/api/forecast", methods=["GET"])
def get_forecast():
    """
    Get the error forecast
    ---
    tags:
      - Machine Learning
    summary: Errors expected in the next 24 hours and 7 days, with a 90 % interval
    responses:
      200:
        description: Real history, forecast and trend. "waiting" means not enough history yet
      503:
        description: MongoDB unavailable
    """
    try:
        document = current_app.extensions["mongo_db"]["forecasts"].find_one({"_id": "errors"})
    except PyMongoError:
        current_app.logger.exception("Forecast retrieval failed")
        return jsonify(error="MongoDB unavailable"), 503
    if not document:
        return jsonify(status="waiting", message="The model has not run yet"), 200
    return jsonify(status="ready", **with_dates(document)), 200
