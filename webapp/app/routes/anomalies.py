"""Anomalies trouvees par le service ml-worker : liste, detail et etat du modele."""
import re
from datetime import timedelta, timezone

from elasticsearch import Elasticsearch
from flask import Blueprint, current_app, jsonify, request
from pymongo.errors import PyMongoError

from ..es_errors import ElasticsearchException

bp = Blueprint("anomalies", __name__)

INDEX = "logs-ecommerce"
KINDS = ("surge", "drop", "errors", "latency")
ALL_SERVICES = "all-services"


def collection(name="anomalies"):
    return current_app.extensions["mongo_db"][name]


def iso(value):
    return value.replace(tzinfo=timezone.utc).isoformat() if value else None


def serialize(document):
    dates = ("start", "end", "detected_at", "updated_at", "last_run")
    return {
        ("id" if key == "_id" else key): iso(value) if key in dates else value
        for key, value in document.items()
    }


@bp.route("/api/anomalies", methods=["GET"])
def list_anomalies():
    """
    List anomalies
    ---
    tags:
      - Machine Learning
    summary: Anomalies found by the model, most recent first
    parameters:
      - in: query
        name: service
        type: string
        description: Service name, or all-services for the whole platform
      - in: query
        name: kind
        type: string
        enum: [surge, drop, errors, latency]
      - in: query
        name: min_score
        type: number
        default: 50
        description: Anomaly score, from 50 to 100
      - in: query
        name: page
        type: integer
        default: 1
      - in: query
        name: per_page
        type: integer
        default: 20
    responses:
      200:
        description: Anomalies with pagination
      400:
        description: Invalid parameter
      503:
        description: MongoDB unavailable
    """
    try:
        page = int(request.args.get("page", 1))
        per_page = int(request.args.get("per_page", 20))
        min_score = float(request.args.get("min_score", 50))
    except ValueError:
        return jsonify(error="Invalid parameter"), 400
    kind, service = request.args.get("kind"), request.args.get("service")
    if page < 1 or not 1 <= per_page <= 100 or not 0 <= min_score <= 100:
        return jsonify(error="Invalid parameter"), 400
    if kind and kind not in KINDS:
        return jsonify(error="Invalid kind"), 400

    query = {"score": {"$gte": min_score}}
    if kind:
        query["kind"] = kind
    if service:
        query["service"] = service
    try:
        total = collection().count_documents(query)
        documents = list(
            collection().find(query).sort([("start", -1), ("score", -1)])
            .skip((page - 1) * per_page).limit(per_page)
        )
    except PyMongoError:
        current_app.logger.exception("Anomalies retrieval failed")
        return jsonify(error="MongoDB unavailable"), 503
    return jsonify(
        total=total, page=page, per_page=per_page,
        total_pages=(total + per_page - 1) // per_page,
        anomalies=[serialize(d) for d in documents],
    ), 200


@bp.route("/api/anomalies/status", methods=["GET"])
def anomaly_status():
    """
    Anomaly model status
    ---
    tags:
      - Machine Learning
    summary: State of the model and time of its last run
    responses:
      200:
        description: Model status. "waiting" means that there is not enough history yet
      503:
        description: MongoDB unavailable
    """
    try:
        document = collection("ml_status").find_one({"_id": "anomalies"})
    except PyMongoError:
        current_app.logger.exception("Model status retrieval failed")
        return jsonify(error="MongoDB unavailable"), 503
    if not document:
        return jsonify(status="waiting", message="The model has not run yet"), 200
    document.pop("_id")
    return jsonify(serialize(document)), 200


@bp.route("/api/anomalies/<anomaly_id>", methods=["GET"])
def get_anomaly(anomaly_id):
    """
    Get one anomaly
    ---
    tags:
      - Machine Learning
    summary: One anomaly with its logs and the 12 hours around it
    parameters:
      - in: path
        name: anomaly_id
        type: string
        required: true
    responses:
      200:
        description: Anomaly, logs concerned (50 maximum) and volume per bucket
      404:
        description: Anomaly not found
      503:
        description: MongoDB or Elasticsearch unavailable
    """
    if not re.fullmatch(r"[0-9a-f]{24}", anomaly_id):
        return jsonify(error="Anomaly not found"), 404
    try:
        document = collection().find_one({"_id": anomaly_id})
    except PyMongoError:
        current_app.logger.exception("Anomaly retrieval failed")
        return jsonify(error="MongoDB unavailable"), 503
    if not document:
        return jsonify(error="Anomaly not found"), 404

    def between(start, end):
        filters = [{"range": {"timestamp": {"gte": iso(start), "lt": iso(end)}}}]
        if document["service"] != ALL_SERVICES:
            filters.append({"term": {"service": document["service"]}})
        return filters

    start, end = document["start"], document["end"]
    filters = between(start, end)
    if document["kind"] == "errors":
        filters.append({"terms": {"level": ["ERROR", "CRITICAL"]}})
    order = {"response_time_ms": "desc"} if document["kind"] == "latency" else {"timestamp": "desc"}
    try:
        es = Elasticsearch([current_app.config["ES_URL"]])
        logs = es.search(
            index=INDEX, size=50, track_total_hits=True,
            query={"bool": {"filter": filters}}, sort=[order],
        )
        around = es.search(
            index=INDEX, size=0,
            query={"bool": {"filter": between(
                start - timedelta(hours=12), min(end, start + timedelta(days=7)) + timedelta(hours=12)
            )}},
            aggs={"times": {
                "date_histogram": {
                    "field": "timestamp", "fixed_interval": f"{document['bucket_minutes']}m",
                },
                "aggs": {"errors": {"filter": {"terms": {"level": ["ERROR", "CRITICAL"]}}}},
            }},
        )
    except ElasticsearchException:
        current_app.logger.exception("Anomaly logs retrieval failed")
        return jsonify(error="Elasticsearch unavailable"), 503

    return jsonify(
        **serialize(document),
        total_logs=logs["hits"]["total"]["value"],
        logs=[{"id": hit["_id"], **hit["_source"]} for hit in logs["hits"]["hits"]],
        context=[
            {"time": b["key"], "logs": b["doc_count"], "errors": b["errors"]["doc_count"]}
            for b in around["aggregations"]["times"]["buckets"]
        ],
    ), 200
