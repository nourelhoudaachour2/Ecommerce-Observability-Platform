from flask import Blueprint, current_app, jsonify
from elasticsearch import Elasticsearch
from elasticsearch.exceptions import ElasticsearchException

bp = Blueprint("stats", __name__)


@bp.route("/stats", methods=["GET"])
def get_stats():
    """
    Platform Statistics
    ---
    tags:
      - Statistics
    summary: Retrieve application log statistics
    responses:
      200:
        description: Statistics retrieved successfully
      503:
        description: Elasticsearch unavailable
    """
    try:
        es = Elasticsearch([current_app.config["ES_URL"]])

        response = es.search(
            index="logs-test",
            body={
                "size": 0,
                "track_total_hits": True,
                "aggs": {
                    "by_level": {
                        "terms": {"field": "level.keyword", "size": 20}
                    },
                    "by_service": {
                        "terms": {"field": "service.keyword", "size": 50}
                    },
                    "by_status": {
                        "terms": {"field": "status_code", "size": 20}
                    },
                    "average_response_time": {
                        "avg": {"field": "response_time_ms"}
                    }
                }
            }
        )

        aggs = response["aggregations"]

        return jsonify(
            total_logs=response["hits"]["total"]["value"],
            logs_by_level=aggs["by_level"]["buckets"],
            logs_by_service=aggs["by_service"]["buckets"],
            logs_by_status=aggs["by_status"]["buckets"],
            average_response_time_ms=aggs[
                "average_response_time"
            ]["value"]
        ), 200

    except ElasticsearchException:
        current_app.logger.exception("Statistics retrieval failed")
        return jsonify(error="Elasticsearch unavailable"), 503
