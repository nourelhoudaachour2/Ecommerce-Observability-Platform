"""Page Machine Learning : resume des categories et entites, et reglage des alertes."""
from elasticsearch import Elasticsearch
from flask import Blueprint, current_app, jsonify, render_template, request
from pymongo.errors import PyMongoError

from ..es_errors import ElasticsearchException

bp = Blueprint("machine_learning", __name__)

INDEX = "logs-ecommerce"
DEFAULT_ALERT_SCORE = 80
ENTITIES = ("ip", "email", "url", "username")


@bp.route("/machine-learning", methods=["GET"])
def machine_learning_page():
    return render_template("machine_learning.html")


@bp.route("/api/ml/summary", methods=["GET"])
def ml_summary():
    """
    Get categories, tags and entities
    ---
    tags:
      - Machine Learning
    summary: Automatic categories and tags, values found in messages and alert setting
    responses:
      200:
        description: Summary of the tagged logs
      503:
        description: Elasticsearch or MongoDB unavailable
    """
    terms = {"category": ("category", 20), "ml_tags": ("ml_tags", 10)}
    terms.update({name: (f"entities.{name}", 5) for name in ENTITIES})
    try:
        response = Elasticsearch([current_app.config["ES_URL"]]).search(
            index=INDEX, size=0, track_total_hits=True,
            aggs={
                "tagged": {"filter": {"exists": {"field": "category"}}},
                **{k: {"terms": {"field": f, "size": n}} for k, (f, n) in terms.items()},
            },
        )
        setting = current_app.extensions["mongo_db"]["ml_settings"].find_one({"_id": "alerts"})
    except ElasticsearchException:
        current_app.logger.exception("Machine learning summary failed")
        return jsonify(error="Elasticsearch unavailable"), 503
    except PyMongoError:
        current_app.logger.exception("Machine learning settings retrieval failed")
        return jsonify(error="MongoDB unavailable"), 503

    aggs = response["aggregations"]
    values = {
        name: [
            {"value": b.get("key_as_string", b["key"]), "count": b["doc_count"]}
            for b in aggs[name]["buckets"]
        ]
        for name in terms
    }
    return jsonify(
        total_logs=response["hits"]["total"]["value"], tagged_logs=aggs["tagged"]["doc_count"],
        categories=values["category"], tags=values["ml_tags"],
        entities={name: values[name] for name in ENTITIES},
        alert_min_score=(setting or {}).get("min_score", DEFAULT_ALERT_SCORE),
    ), 200


@bp.route("/api/ml/settings", methods=["PUT"])
def save_ml_settings():
    """
    Set the alert score
    ---
    tags:
      - Machine Learning
    summary: Anomalies with at least this score create an alert (admin and analyst)
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required: [alert_min_score]
          properties:
            alert_min_score:
              type: integer
              minimum: 50
              maximum: 100
              example: 80
    responses:
      200:
        description: Setting saved
      400:
        description: Invalid score
      403:
        description: Read-only role
      503:
        description: MongoDB unavailable
    """
    data = request.get_json(silent=True)
    score = data.get("alert_min_score") if isinstance(data, dict) else None
    if type(score) is not int or not 50 <= score <= 100:
        return jsonify(error="Choose a score between 50 and 100."), 400
    try:
        current_app.extensions["mongo_db"]["ml_settings"].update_one(
            {"_id": "alerts"}, {"$set": {"min_score": score}}, upsert=True
        )
    except PyMongoError:
        current_app.logger.exception("Machine learning settings save failed")
        return jsonify(error="MongoDB unavailable"), 503
    return jsonify(alert_min_score=score), 200
