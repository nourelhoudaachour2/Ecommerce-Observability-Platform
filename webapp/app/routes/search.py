from flask import Blueprint, current_app, jsonify, request, Response
import json
import redis
import hashlib
import csv
import io
import itertools

from elasticsearch import Elasticsearch, helpers
from elasticsearch import NotFoundError
from app.es_errors import ElasticsearchException
from pymongo.errors import PyMongoError
from bson import ObjectId

from app.services.search_history import record_search_history
from app.services.intelligent_search import fuzzy_text_query

bp = Blueprint("search", __name__)

CACHE_TTL = 300
INDEX = "logs-ecommerce"
SORT_FIELDS = ("timestamp", "level", "service", "status_code")
MAX_WINDOW = 10000  # Elasticsearch ne pagine pas au-dela
MAX_EXPORT = 100000
TEXT_FIELDS = ["message", "event.text", "service.text", "endpoint.text"]


def get_es():
    return Elasticsearch([current_app.config["ES_URL"]])


def get_redis():
    return redis.Redis(
        host=current_app.config["REDIS_HOST"],
        port=current_app.config["REDIS_PORT"],
        decode_responses=True,
        socket_connect_timeout=2
    )


def get_cache_key(params):
    raw = json.dumps(params, sort_keys=True)
    return "search:" + hashlib.sha256(raw.encode()).hexdigest()


def get_cached(key):
    try:
        return get_redis().get(key)
    except redis.RedisError:
        current_app.logger.warning("Redis unavailable")
        return None


def set_cached(key, value):
    try:
        get_redis().setex(key, CACHE_TTL, json.dumps(value))
    except redis.RedisError:
        current_app.logger.warning("Redis cache write failed")


def invalidate_search_cache():
    try:
        client = get_redis()
        keys = list(client.scan_iter(match="search:*"))
        if keys:
            client.delete(*keys)
    except redis.RedisError:
        current_app.logger.warning("Redis cache invalidation failed")


def refresh_search_results():
    """Rend les nouveaux logs visibles, puis oublie les anciens resultats en cache."""
    try:
        get_es().indices.refresh(index=INDEX)
    except ElasticsearchException:
        current_app.logger.warning("Elasticsearch refresh failed")
    invalidate_search_cache()


def sort_order(sort_by, sort):
    """Tri demande, puis les plus recents d'abord pour departager."""
    order = [{sort_by: {"order": sort}}]
    if sort_by != "timestamp":
        order.append({"timestamp": {"order": "desc"}})
    return order


def page_count(total, per_page):
    return min((total + per_page - 1) // per_page, MAX_WINDOW // per_page)


def format_logs(hits):
    return [
        {"id": hit["_id"], **hit["_source"]}
        for hit in hits
    ]


def record_history(endpoint, query, filters, page, per_page, sort, total):
    record_search_history(
        endpoint=endpoint,
        query=query,
        filters=filters,
        page=page,
        per_page=per_page,
        sort=sort,
        result_count=total
    )


@bp.route("/logs", methods=["GET"])
def search_logs():
    """
    Search and filter application logs.
    ---
    tags:
      - Search
    summary: Full-text search and filter logs
    parameters:
      - name: q
        in: query
        type: string
      - name: level
        in: query
        type: string
      - name: service
        in: query
        type: string
      - name: status_code
        in: query
        type: integer
      - name: start_date
        in: query
        type: string
      - name: end_date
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
      - name: sort
        in: query
        type: string
        enum: [asc, desc]
        default: desc
      - name: sort_by
        in: query
        type: string
        enum: [timestamp, level, service, status_code]
        default: timestamp
    responses:
      200:
        description: Search results retrieved
      400:
        description: Invalid parameters
      503:
        description: Elasticsearch unavailable
    """
    try:
        page = request.args.get("page", 1, type=int)
        per_page = request.args.get("per_page", 20, type=int)
        sort = request.args.get("sort", "desc")

        if page < 1 or not 1 <= per_page <= 100:
            return jsonify(error="Invalid pagination parameters"), 400

        sort_by = request.args.get("sort_by", "timestamp")

        if sort not in ("asc", "desc") or sort_by not in SORT_FIELDS:
            return jsonify(error="Invalid sort parameter"), 400

        if page * per_page > MAX_WINDOW:
            return jsonify(
                error=f"Only the first {MAX_WINDOW} logs can be browsed. Add a filter."
            ), 400

        filters = []

        for field in ("level", "service"):
            value = request.args.get(field)
            if value:
                filters.append({"term": {field: value}})

        status_code = request.args.get("status_code", type=int)
        if status_code is not None:
            filters.append({"term": {"status_code": status_code}})

        start_date = request.args.get("start_date")
        end_date = request.args.get("end_date")

        if start_date or end_date:
            date_range = {}
            if start_date:
                date_range["gte"] = start_date
            if end_date:
                date_range["lte"] = end_date
            filters.append({"range": {"timestamp": date_range}})

        query_text = request.args.get("q", "").strip()

        if query_text:
            query = {
                "bool": {
                    "must": [fuzzy_text_query(
                        query_text,
                        TEXT_FIELDS
                    )],
                    "filter": filters
                }
            }
        else:
            query = {"bool": {"filter": filters}}

        cache_key = get_cache_key({
            "index": INDEX,
            "query": query,
            "page": page,
            "per_page": per_page,
            "sort": [sort_by, sort]
        })

        cached = get_cached(cache_key)

        if cached:
            result = json.loads(cached)
            logs = result["logs"]
            total = result["total"]
            cache_status = "HIT"
        else:
            response = get_es().search(
                index=INDEX,
                body={
                    "query": query,
                    "from": (page - 1) * per_page,
                    "size": per_page,
                    "sort": sort_order(sort_by, sort),
                    "track_total_hits": True
                }
            )

            logs = format_logs(response["hits"]["hits"])
            total = response["hits"]["total"]["value"]
            cache_status = "MISS"

            set_cached(cache_key, {"logs": logs, "total": total})

        record_history(
            "/logs",
            query_text,
            {
                "level": request.args.get("level"),
                "service": request.args.get("service"),
                "status_code": status_code,
                "start_date": start_date,
                "end_date": end_date
            },
            page, per_page, sort, total
        )

        result = jsonify(
            total=total,
            page=page,
            per_page=per_page,
            total_pages=page_count(total, per_page),
            logs=logs
        )
        result.headers["X-Cache"] = cache_status
        return result, 200

    except (ValueError, TypeError):
        return jsonify(error="Invalid search parameters"), 400
    except ElasticsearchException:
        current_app.logger.exception("Elasticsearch search failed")
        return jsonify(error="Elasticsearch unavailable"), 503
    except PyMongoError:
        current_app.logger.exception("Search history failed")
        return jsonify(error="MongoDB unavailable"), 503


@bp.route("/logs/search", methods=["POST"])
def advanced_search_logs():
    """
    Search logs with JSON filters
    ---
    tags:
      - Search
    summary: Search logs with JSON filters
    consumes:
      - application/json
    parameters:
      - name: body
        in: body
        required: true
        schema:
          type: object
          properties:
            query:
              type: string
              example: payment
            filters:
              type: object
              properties:
                level:
                  type: string
                  example: ERROR
                service:
                  type: string
                  example: payment-service
                status_code:
                  type: integer
                  example: 500
            pagination:
              type: object
              properties:
                page:
                  type: integer
                  example: 1
                per_page:
                  type: integer
                  example: 20
            sort:
              type: string
              enum: [asc, desc]
    responses:
      200:
        description: Matching logs with pagination
      400:
        description: Invalid search
      503:
        description: Elasticsearch unavailable
    """
    try:
        data = request.get_json(silent=True)

        if not isinstance(data, dict):
            return jsonify(error="A JSON object is required"), 400

        filters_data = data.get("filters", {})
        pagination = data.get("pagination", {})

        if not isinstance(filters_data, dict) or not isinstance(pagination, dict):
            return jsonify(error="Invalid filters or pagination"), 400

        page = pagination.get("page", 1)
        per_page = pagination.get("per_page", 20)
        sort = data.get("sort", "desc")
        query_text = data.get("query", "")

        if (
            type(page) is not int or type(per_page) is not int
            or page < 1 or not 1 <= per_page <= 100
        ):
            return jsonify(error="Invalid pagination parameters"), 400

        if sort not in ("asc", "desc"):
            return jsonify(error="Invalid sort parameter"), 400

        if not isinstance(query_text, str):
            return jsonify(error="query must be a string"), 400

        filters = []

        for field in ("level", "service"):
            value = filters_data.get(field)
            if value is not None:
                if not isinstance(value, str):
                    return jsonify(error=f"{field} must be a string"), 400
                if value:
                    filters.append({"term": {field: value}})

        status_code = filters_data.get("status_code")
        if status_code is not None:
            if type(status_code) is not int:
                return jsonify(error="status_code must be an integer"), 400
            filters.append({"term": {"status_code": status_code}})

        must = []
        if query_text.strip():
            must.append(fuzzy_text_query(
                query_text,
                TEXT_FIELDS
            ))

        query = {"bool": {"filter": filters, "must": must}}

        response = get_es().search(
            index=INDEX,
            body={
                "query": query,
                "from": (page - 1) * per_page,
                "size": per_page,
                "sort": sort_order("timestamp", sort),
                "track_total_hits": True
            }
        )

        logs = format_logs(response["hits"]["hits"])
        total = response["hits"]["total"]["value"]

        record_history(
            "/logs/search", query_text.strip(), filters_data,
            page, per_page, sort, total
        )

        return jsonify(
            total=total,
            page=page,
            per_page=per_page,
            total_pages=(total + per_page - 1) // per_page,
            logs=logs
        ), 200

    except (ValueError, TypeError):
        return jsonify(error="Invalid search parameters"), 400
    except ElasticsearchException:
        current_app.logger.exception("Advanced search failed")
        return jsonify(error="Elasticsearch unavailable"), 503
    except PyMongoError:
        return jsonify(error="MongoDB unavailable"), 503


@bp.route("/logs/export", methods=["POST"])
def export_logs():
    """
    Export matching logs as CSV
    ---
    tags:
      - Search
    summary: Export matching logs as CSV
    consumes:
      - application/json
    produces:
      - text/csv
    parameters:
      - name: body
        in: body
        required: true
        schema:
          type: object
          properties:
            query:
              type: string
              example: payment
            filters:
              type: object
              properties:
                level:
                  type: string
                  example: ERROR
                service:
                  type: string
                  example: payment-service
                status_code:
                  type: integer
                  example: 500
                start_date:
                  type: string
                  example: "2026-12-01"
                end_date:
                  type: string
                  example: "2026-12-31"
    responses:
      200:
        description: CSV file, 100000 logs maximum
      400:
        description: Invalid filters
      503:
        description: Elasticsearch unavailable
    """
    try:
        data = request.get_json(silent=True)

        if not isinstance(data, dict):
            return jsonify(error="A JSON object is required"), 400

        filters_data = data.get("filters", {})
        query_text = data.get("query", "")

        if not isinstance(filters_data, dict):
            return jsonify(error="Invalid filters"), 400
        if not isinstance(query_text, str):
            return jsonify(error="query must be a string"), 400

        filters = []
        for field in ("level", "service"):
            value = filters_data.get(field)
            if value is not None:
                if not isinstance(value, str):
                    return jsonify(error=f"{field} must be a string"), 400
                if value:
                    filters.append({"term": {field: value}})

        status_code = filters_data.get("status_code")
        if status_code is not None:
            if type(status_code) is not int:
                return jsonify(error="status_code must be an integer"), 400
            filters.append({"term": {"status_code": status_code}})

        dates = {
            bound: filters_data[name]
            for bound, name in (("gte", "start_date"), ("lte", "end_date"))
            if filters_data.get(name)
        }
        if not all(isinstance(value, str) for value in dates.values()):
            return jsonify(error="Dates must be strings"), 400
        if dates:
            filters.append({"range": {"timestamp": dates}})

        sort, sort_by = data.get("sort", "desc"), data.get("sort_by", "timestamp")
        if sort not in ("asc", "desc") or sort_by not in SORT_FIELDS:
            return jsonify(error="Invalid sort parameter"), 400

        must = []
        if query_text.strip():
            must.append(fuzzy_text_query(query_text.strip(), TEXT_FIELDS))

        hits = helpers.scan(
            get_es(), index=INDEX, size=2000, preserve_order=True,
            query={
                "query": {"bool": {"filter": filters, "must": must}},
                "sort": sort_order(sort_by, sort),
            },
        )

        output = io.StringIO()
        fields = [
            "timestamp", "level", "service", "event", "message",
            "method", "endpoint", "status_code", "response_time_ms",
            "request_id", "user_id"
        ]

        writer = csv.DictWriter(
            output, fieldnames=fields, extrasaction="ignore"
        )
        writer.writeheader()

        for hit in itertools.islice(hits, MAX_EXPORT):
            writer.writerow(hit["_source"])

        return Response(
            output.getvalue(),
            mimetype="text/csv",
            headers={
                "Content-Disposition": "attachment; filename=logs_export.csv"
            }
        ), 200

    except (ElasticsearchException, helpers.ScanError):
        current_app.logger.exception("Log export failed")
        return jsonify(error="Elasticsearch unavailable"), 503


@bp.route("/logs/<log_id>", methods=["GET"])
def get_log(log_id):
    """
    Get one log
    ---
    tags:
      - Search
    summary: Get one log
    parameters:
      - name: log_id
        in: path
        type: string
        required: true
        description: Log identifier
    responses:
      200:
        description: Log found
      404:
        description: Log not found
      503:
        description: Elasticsearch unavailable
    """
    try:
        response = get_es().get(index=INDEX, id=log_id)
        return jsonify({"id": response["_id"], **response["_source"]}), 200
    except NotFoundError:
        return jsonify(error="Log not found"), 404
    except ElasticsearchException:
        current_app.logger.exception("Get log failed")
        return jsonify(error="Elasticsearch unavailable"), 503


@bp.route("/search-history", methods=["GET"])
def get_search_history():
    """
    Retrieve search history from MongoDB.
    ---
    tags:
      - Search History
    summary: Get paginated search history
    parameters:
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
        description: Search history retrieved successfully
      400:
        description: Invalid pagination
      503:
        description: MongoDB unavailable
    """
    try:
        page = request.args.get("page", 1, type=int)
        per_page = request.args.get("per_page", 20, type=int)

        if page < 1 or not 1 <= per_page <= 100:
            return jsonify(error="Invalid pagination parameters"), 400

        collection = current_app.extensions["mongo_db"]["search_history"]
        total = collection.count_documents({})
        records = list(
            collection.find().sort("timestamp", -1)
            .skip((page - 1) * per_page).limit(per_page)
        )

        history = [{
            "id": str(item["_id"]),
            "endpoint": item["endpoint"],
            "query": item["query"],
            "filters": item["filters"],
            "pagination": item["pagination"],
            "sort": item["sort"],
            "result_count": item["result_count"],
            "timestamp": item["timestamp"].isoformat()
        } for item in records]

        return jsonify(
            total=total, page=page, per_page=per_page, history=history
        ), 200

    except PyMongoError:
        current_app.logger.exception("MongoDB search history retrieval failed")
        return jsonify(error="MongoDB unavailable"), 503


@bp.route("/search-history/<history_id>", methods=["GET"])
def get_search_history_by_id(history_id):
    """
    Get one search from the history
    ---
    tags:
      - Search History
    summary: Get one search from the history
    parameters:
      - name: history_id
        in: path
        type: string
        required: true
        description: Search identifier
    responses:
      200:
        description: Search found
      400:
        description: Invalid identifier
      404:
        description: Search not found
      503:
        description: MongoDB unavailable
    """
    try:
        if not ObjectId.is_valid(history_id):
            return jsonify(error="Invalid history ID"), 400

        record = current_app.extensions["mongo_db"]["search_history"].find_one(
            {"_id": ObjectId(history_id)}
        )

        if record is None:
            return jsonify(error="Search history not found"), 404

        return jsonify({
            "id": str(record["_id"]),
            "endpoint": record["endpoint"],
            "query": record["query"],
            "filters": record["filters"],
            "pagination": record["pagination"],
            "sort": record["sort"],
            "result_count": record["result_count"],
            "timestamp": record["timestamp"].isoformat()
        }), 200

    except PyMongoError:
        current_app.logger.exception("Search history retrieval failed")
        return jsonify(error="MongoDB unavailable"), 503


@bp.route("/search-history/<history_id>", methods=["DELETE"])
def delete_search_history(history_id):
    """
    Delete one search from the history
    ---
    tags:
      - Search History
    summary: Delete one search from the history
    parameters:
      - name: history_id
        in: path
        type: string
        required: true
        description: Search identifier
    responses:
      204:
        description: Search deleted
      400:
        description: Invalid identifier
      404:
        description: Search not found
      503:
        description: MongoDB unavailable
    """
    try:
        if not ObjectId.is_valid(history_id):
            return jsonify(error="Invalid history ID"), 400

        result = current_app.extensions["mongo_db"]["search_history"].delete_one(
            {"_id": ObjectId(history_id)}
        )

        if result.deleted_count == 0:
            return jsonify(error="Search history not found"), 404

        return "", 204

    except PyMongoError:
        current_app.logger.exception("Search history deletion failed")
        return jsonify(error="MongoDB unavailable"), 503
