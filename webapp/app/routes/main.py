import time

from elasticsearch import Elasticsearch
from flask import Blueprint, current_app, jsonify, redirect, render_template, request, url_for

from ..health import check_all

bp = Blueprint("main", __name__)


@bp.route("/", methods=["GET"])
def index():
    """
    API Home
    ---
    tags:
      - System
    summary: Vérifier le démarrage de l'application
    responses:
      200:
        description: Application opérationnelle
      302:
        description: Un navigateur est envoyé vers le dashboard
    """
    formats = ["application/json", "text/html"]
    if request.accept_mimetypes.best_match(formats, default=formats[0]) == "text/html":
        return redirect(url_for("main.dashboard"))
    return jsonify(
        service="ecommerce-observability-platform",
        status="running",
    )


@bp.route("/health", methods=["GET"])
def health():
    """
    Health Check
    ---
    tags:
      - System
    summary: Vérifier l'état des services
    responses:
      200:
        description: Tous les services fonctionnent
      503:
        description: Un ou plusieurs services sont indisponibles
    """
    services = check_all(current_app.config)
    healthy = all(state == "up" for state in services.values())
    return jsonify(status="ok" if healthy else "degraded", services=services), (
        200 if healthy else 503
    )


@bp.route("/upload-files", methods=["GET"])
def upload_page():
    return render_template("upload_files.html")


@bp.route("/dashboard", methods=["GET"])
def dashboard():
    return render_template("dashboard.html")


def _timed(fn):
    start = time.perf_counter()
    try:
        fn()
        state = "up"
    except Exception:
        state = "down"
    return {
        "status": state,
        "latency_ms": round((time.perf_counter() - start) * 1000),
    }


@bp.route("/dashboard/data", methods=["GET"])
def dashboard_data():
    """
    Get live dashboard data
    ---
    tags:
      - Dashboard
    summary: Get live dashboard data
    responses:
      200:
        description: Today's log count, latest logs and state of the services
    """
    es = Elasticsearch([current_app.config["ES_URL"]])
    db = current_app.extensions["mongo_db"]

    def ping_redis():
        import redis
        url = current_app.config.get("REDIS_URL", "redis://redis:6379/0")
        redis.Redis.from_url(url).ping()

    services = {
        "elasticsearch": _timed(lambda: es.info()),
        "mongodb": _timed(lambda: db.command("ping")),
        "redis": _timed(ping_redis),
    }

    try:
        today = es.count(
            index="logs-ecommerce",
            body={"query": {"range": {"timestamp": {"gte": "now/d"}}}},
        )["count"]
    except Exception:
        today = 0

    try:
        res = es.search(
            index="logs-ecommerce",
            body={
                "size": 3,
                "sort": [{"timestamp": {"order": "desc"}}],
                "_source": [
                    "timestamp", "level", "service",
                    "event", "message", "status_code",
                ],
            },
        )
        recent = [h["_source"] for h in res["hits"]["hits"]]
    except Exception:
        recent = []

    return jsonify(
        logs_today=today,
        recent_logs=recent,
        services=services,
    ), 200


@bp.route("/log-explorer", methods=["GET"])
def log_explorer():
    return render_template("log_explorer.html")


def simulated_details(service, event, endpoint):
    """Champs metier des logs simules, identiques a ceux de scripts/generate_logs.py."""
    import random
    import uuid

    details = {
        "endpoint": endpoint,
        "request_id": f"req_{uuid.uuid4().hex[:16]}",
        "user_id": f"user_{random.randint(0, 299):05d}",
    }
    if service in ("catalog-service", "cart-service", "inventory-service"):
        details["product_id"] = random.randint(1, 500)
    if service in ("order-service", "payment-service"):
        details["order_id"] = f"ORD-{random.randint(100000, 999999)}"
        details["currency"] = "TND"
    if service == "payment-service":
        details["payment_method"] = random.choice(
            ["card", "paypal", "cash_on_delivery", "bank_transfer"]
        )
    return details


# NEXORA LOG SIMULATOR
@bp.route("/log-simulator", methods=["GET"])
def log_simulator():
    from flask import render_template
    return render_template("log_simulator.html")


@bp.route("/simulator/batch", methods=["POST"])
def simulator_batch():
    """
    Generate simulated logs
    ---
    tags:
      - Simulator
    summary: Generate simulated logs
    consumes:
      - application/json
    parameters:
      - name: body
        in: body
        required: true
        schema:
          type: object
          properties:
            count:
              type: integer
              minimum: 1
              maximum: 500
              example: 10
            services:
              type: array
              items:
                type: string
              example: [order-service, payment-service]
            levels:
              type: array
              items:
                type: string
              example: [INFO, WARN, ERROR]
    responses:
      200:
        description: Logs published to Kafka
      400:
        description: Invalid count, service or level
      503:
        description: Kafka unavailable
    """
    import random
    from datetime import datetime, timezone
    from flask import request, jsonify, current_app

    services_allowed = [
        "auth-service", "catalog-service", "cart-service",
        "order-service", "payment-service", "inventory-service",
        "shipping-service"
    ]
    levels_allowed = ["INFO", "DEBUG", "WARN", "ERROR"]

    payload = request.get_json(silent=True) or {}
    count = payload.get("count", 10)
    services = payload.get("services", services_allowed)
    levels = payload.get("levels", levels_allowed)

    if not isinstance(count, int) or count < 1 or count > 500:
        return jsonify(error="Count must be between 1 and 500"), 400

    if not isinstance(services, list) or not services or any(x not in services_allowed for x in services):
        return jsonify(error="Select valid services"), 400

    if not isinstance(levels, list) or not levels or any(x not in levels_allowed for x in levels):
        return jsonify(error="Select valid log levels"), 400

    examples = {
        "auth-service": [
            ("user_login", "User logged in", "POST", "/api/auth/login", 200),
            ("user_register", "User account created", "POST", "/api/auth/register", 201),
            ("token_validation", "User session validated", "GET", "/api/auth/validate", 200)
        ],
        "catalog-service": [
            ("product_view", "Product details returned", "GET", "/api/products", 200),
            ("product_search", "Search completed", "GET", "/api/search", 200),
            ("product_not_found", "Product not found", "GET", "/api/products/item", 404)
        ],
        "cart-service": [
            ("add_to_cart", "Item added to cart", "POST", "/api/cart/items", 201),
            ("remove_from_cart", "Item removed from cart", "DELETE", "/api/cart/items", 200),
            ("cart_failed", "Failed to update cart", "POST", "/api/cart/items", 500)
        ],
        "order-service": [
            ("order_created", "Order created successfully", "POST", "/api/orders", 201),
            ("order_completed", "Order completed", "POST", "/api/orders/complete", 200),
            ("order_failed", "Failed to process order", "POST", "/api/orders", 500)
        ],
        "payment-service": [
            ("payment_processed", "Payment processed successfully", "POST", "/api/payments", 200),
            ("payment_pending", "Payment is pending", "POST", "/api/payments", 202),
            ("payment_failed", "Payment declined by bank", "POST", "/api/payments", 402)
        ],
        "inventory-service": [
            ("stock_check", "Stock level checked", "GET", "/api/inventory", 200),
            ("stock_updated", "Stock level updated", "PUT", "/api/inventory", 200),
            ("low_stock", "Low stock warning", "GET", "/api/inventory", 200)
        ],
        "shipping-service": [
            ("shipment_created", "Shipment label generated", "POST", "/api/shipping", 201),
            ("shipment_delayed", "Delayed shipment", "GET", "/api/shipping/status", 202),
            ("shipment_delivered", "Shipment delivered", "PUT", "/api/shipping/status", 200)
        ]
    }

    actions = []
    generated_logs = []

    for _ in range(count):
        service = random.choice(services)
        event, message, method, endpoint, normal_status = random.choice(examples[service])
        level = random.choice(levels)

        status = normal_status
        if level == "ERROR":
            status = random.choice([400, 401, 404, 500, 502])
        elif level == "WARN":
            status = random.choice([202, 400, 429])

        now = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
        log = {
            "timestamp": now,
            "level": level,
            "service": service,
            "event": event,
            "message": message,
            "method": method,
            "status_code": status,
            "response_time_ms": random.randint(20, 1500),
            "ip_address": ".".join(str(random.randint(1, 254)) for _ in range(4)),
            "user_agent": "NEXORA-Simulator/1.0",
            "session_id": "sess_" + str(random.randint(100000, 999999)),
            "amount": round(random.uniform(5, 500), 2)
        }
        log.update(simulated_details(service, event, endpoint))
        generated_logs.append(log)
        actions.append({"_index": "logs-ecommerce", "_source": log})

    try:
        from app.services.kafka.producer import publish_logs

        success = publish_logs(generated_logs)

        if success != len(generated_logs):
            return jsonify(
                error="Kafka publishing failed",
                published=success,
                requested=len(generated_logs)
            ), 503

        return jsonify(
            inserted=success,
            published_to="Kafka",
            topic="ecommerce-logs",
            logs=generated_logs[-min(success, 100):],
            message="Logs published to Kafka successfully"
        ), 200

    except Exception:
        current_app.logger.exception("Simulator Kafka error")
        return jsonify(error="Kafka unavailable"), 503


# Retrieve all simulator logs generated today
@bp.route("/simulator/logs", methods=["GET"])
def simulator_today_logs():
    """
    List today's simulated logs
    ---
    tags:
      - Simulator
    summary: List today's simulated logs
    responses:
      200:
        description: Simulated logs of the day, 5000 maximum
      500:
        description: Elasticsearch unavailable
    """
    from flask import jsonify, current_app
    from elasticsearch import Elasticsearch

    try:
        es = Elasticsearch([current_app.config["ES_URL"]])
        result = es.search(
            index="logs-ecommerce",
            body={
                "size": 5000,
                "query": {
                    "bool": {
                        "filter": [
                            {"term": {"user_agent.keyword": "NEXORA-Simulator/1.0"}},
                            {"range": {"timestamp": {"gte": "now/d"}}}
                        ]
                    }
                },
                "sort": [{"timestamp": {"order": "desc"}}]
            }
        )

        logs = [hit["_source"] for hit in result["hits"]["hits"]]
        return jsonify(total=len(logs), logs=logs), 200

    except Exception:
        current_app.logger.exception("Unable to retrieve simulator logs")
        return jsonify(error="Unable to retrieve today's simulator logs"), 500


@bp.route("/search-history-page", methods=["GET"])
def search_history_page():
    return render_template("search_history.html")


@bp.route("/alerts-page", methods=["GET"])
def alerts_page():
    return render_template("alerts.html")


@bp.route("/metadata-explorer", methods=["GET"])
def metadata_explorer_page():
    return render_template("metadata.html")
