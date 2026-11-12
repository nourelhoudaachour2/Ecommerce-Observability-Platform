from flask import Blueprint, current_app, jsonify

from ..health import check_all

bp = Blueprint("main", __name__)


@bp.route("/")
def index():
    return jsonify(
        service="ecommerce-observability-platform",
        status="running",
    )


@bp.route("/health")
def health():
    services = check_all(current_app.config)
    healthy = all(state == "up" for state in services.values())
    return jsonify(status="ok" if healthy else "degraded", services=services), (
        200 if healthy else 503
    )
