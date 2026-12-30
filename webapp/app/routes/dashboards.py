"""Dashboard personnalise : chaque utilisateur choisit ses blocs et leur ordre."""
import re
from datetime import datetime, timezone

from bson import ObjectId
from elasticsearch import Elasticsearch
from flask import Blueprint, current_app, jsonify, request
from flask_login import current_user
from pymongo.errors import PyMongoError

from ..es_errors import ElasticsearchException

bp = Blueprint("dashboards", __name__)

INDEX = "logs-ecommerce"
PERIODS = {"24h": "now-24h", "7d": "now-7d", "30d": "now-30d", "all": None}
SERVICE_PATTERN = re.compile(r"[\w.-]{1,60}")

# Blocs du dashboard d'origine
STANDARD_BLOCKS = {
    "total-logs", "logs-today", "errors", "files", "response-time",
    "severity", "services", "status-codes", "health", "recent-logs",
}
# Blocs a ajouter, avec les filtres que chacun accepte
EXTRA_BLOCKS = {
    "top-errors": {"service", "period"},
    "logs-over-time": {"service", "period"},
    "payments": {"period"},
    "service-response-time": {"period"},
}


def layouts():
    return current_app.extensions["mongo_db"]["dashboards"]


def valid_filters(name, values):
    """Filtres d'un bloc, ou ValueError si l'un d'eux est invalide."""
    service, period = values.get("service") or "", values.get("period") or "7d"
    if period not in PERIODS:
        raise ValueError("Choose a valid period.")
    if service and not (
        isinstance(service, str) and SERVICE_PATTERN.fullmatch(service)
    ):
        raise ValueError("Choose a valid service.")
    filters = {"service": service, "period": period}
    return {key: filters[key] for key in sorted(EXTRA_BLOCKS[name])}


def valid_blocks(blocks):
    """Liste de blocs prete a enregistrer, ou ValueError."""
    if not isinstance(blocks, list) or not blocks:
        raise ValueError("Choose at least one block.")
    result, seen = [], set()
    for block in blocks:
        name = block.get("id") if isinstance(block, dict) else None
        if not isinstance(name, str) or name in seen:
            raise ValueError("Invalid block.")
        seen.add(name)
        if name in STANDARD_BLOCKS:
            result.append({"id": name})
        elif name in EXTRA_BLOCKS:
            result.append({"id": name, **valid_filters(name, block)})
        else:
            raise ValueError("Unknown block.")
    return result


@bp.route("/api/dashboard", methods=["GET"])
def get_dashboard():
    """
    Get my dashboard
    ---
    tags:
      - Dashboard
    summary: Get the blocks chosen by the signed-in user
    responses:
      200:
        description: Blocks in display order, or null for the standard dashboard
      503:
        description: MongoDB unavailable
    """
    try:
        document = layouts().find_one({"_id": ObjectId(current_user.id)})
    except PyMongoError:
        current_app.logger.exception("Dashboard retrieval failed")
        return jsonify(error="MongoDB unavailable"), 503
    return jsonify(blocks=document["blocks"] if document else None), 200


@bp.route("/api/dashboard", methods=["PUT"])
def save_dashboard():
    """
    Save my dashboard
    ---
    tags:
      - Dashboard
    summary: Save the blocks chosen by the signed-in user
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required: [blocks]
          properties:
            blocks:
              type: array
              description: Visible blocks, in display order
              items:
                type: object
                properties:
                  id:
                    type: string
                    example: top-errors
                  service:
                    type: string
                    example: payment-service
                  period:
                    type: string
                    enum: [24h, 7d, 30d, all]
    responses:
      200:
        description: Dashboard saved
      400:
        description: Invalid blocks
      503:
        description: MongoDB unavailable
    """
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="A JSON object is required"), 400
    try:
        blocks = valid_blocks(data.get("blocks"))
    except (ValueError, TypeError) as error:
        message = str(error) if type(error) is ValueError else "Invalid block."
        return jsonify(error=message), 400

    try:
        layouts().update_one(
            {"_id": ObjectId(current_user.id)},
            {"$set": {"blocks": blocks, "updated_at": datetime.now(timezone.utc)}},
            upsert=True,
        )
    except PyMongoError:
        current_app.logger.exception("Dashboard save failed")
        return jsonify(error="MongoDB unavailable"), 503
    return jsonify(blocks=blocks), 200


@bp.route("/api/dashboard", methods=["DELETE"])
def reset_dashboard():
    """
    Reset my dashboard
    ---
    tags:
      - Dashboard
    summary: Go back to the standard dashboard
    responses:
      204:
        description: Dashboard reset
      503:
        description: MongoDB unavailable
    """
    try:
        layouts().delete_one({"_id": ObjectId(current_user.id)})
    except PyMongoError:
        current_app.logger.exception("Dashboard reset failed")
        return jsonify(error="MongoDB unavailable"), 503
    return "", 204


def block_query(name, filters):
    """Requete Elasticsearch d'un bloc."""
    since, conditions = PERIODS[filters["period"]], []
    if since:
        conditions.append({"range": {"timestamp": {"gte": since, "lte": "now"}}})
    if filters.get("service"):
        conditions.append({"term": {"service": filters["service"]}})

    if name == "top-errors":
        conditions.append({"terms": {"level": ["ERROR", "CRITICAL"]}})
        aggs = {"items": {"terms": {"field": "event", "size": 6}}}
    elif name == "logs-over-time":
        hourly = filters["period"] in ("24h", "7d")
        histogram = {
            "field": "timestamp",
            "calendar_interval": "hour" if hourly else "day",
        }
        if since:
            histogram["extended_bounds"] = {"min": since, "max": "now"}
        aggs = {"items": {"date_histogram": histogram}}
    elif name == "payments":
        conditions.append({"term": {"event": "payment_processed"}})
        aggs = {
            "items": {"terms": {"field": "payment_method", "size": 6}},
            "failed": {"filter": {"terms": {"level": ["ERROR", "CRITICAL"]}}},
        }
    else:
        aggs = {"items": {
            "terms": {"field": "service", "size": 8, "order": {"average": "desc"}},
            "aggs": {"average": {"avg": {"field": "response_time_ms"}}},
        }}
    return {
        "size": 0, "track_total_hits": True,
        "query": {"bool": {"filter": conditions}}, "aggs": aggs,
    }


@bp.route("/api/dashboard/blocks/<name>", methods=["GET"])
def get_block(name):
    """
    Get the data of an optional block
    ---
    tags:
      - Dashboard
    summary: Data of a block that users can add to their dashboard
    parameters:
      - in: path
        name: name
        type: string
        required: true
        enum: [top-errors, logs-over-time, payments, service-response-time]
      - in: query
        name: service
        type: string
        description: Used by top-errors and logs-over-time
      - in: query
        name: period
        type: string
        enum: [24h, 7d, 30d, all]
        default: 7d
    responses:
      200:
        description: Total and values of the block
      400:
        description: Invalid filter
      404:
        description: Unknown block
      503:
        description: Elasticsearch unavailable
    """
    if name not in EXTRA_BLOCKS:
        return jsonify(error="Unknown block."), 404
    try:
        filters = valid_filters(name, request.args)
    except ValueError as error:
        return jsonify(error=str(error)), 400

    try:
        response = Elasticsearch([current_app.config["ES_URL"]]).search(
            index=INDEX, body=block_query(name, filters)
        )
    except ElasticsearchException:
        current_app.logger.exception("Dashboard block failed")
        return jsonify(error="Elasticsearch unavailable"), 503

    aggs = response["aggregations"]
    items = [
        {
            "label": bucket["key"],
            "value": bucket["average"]["value"] if "average" in bucket
            else bucket["doc_count"],
        }
        for bucket in aggs["items"]["buckets"]
    ]
    result = {
        "total": response["hits"]["total"]["value"],
        "items": [item for item in items if item["value"] is not None],
    }
    if "failed" in aggs:
        result["failed"] = aggs["failed"]["doc_count"]
    return jsonify(result), 200
