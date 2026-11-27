from flask import Blueprint, current_app, jsonify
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
    """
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
