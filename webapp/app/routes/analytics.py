"""Page Kibana Analytics : le dashboard Kibana integre dans NEXORA."""
import os

import requests
from flask import Blueprint, jsonify, render_template

bp = Blueprint("analytics", __name__)

DASHBOARD_ID = "nexora-dashboard"


def kibana_url():
    """Adresse de Kibana vue par le serveur (reseau Docker)."""
    return os.getenv("KIBANA_URL", "http://kibana:5601").rstrip("/")


@bp.route("/analytics", methods=["GET"])
def analytics_page():
    return render_template(
        "analytics.html",
        dashboard_id=DASHBOARD_ID,
        kibana_public_url=os.getenv("KIBANA_PUBLIC_URL", "").rstrip("/"),
        kibana_port=int(os.getenv("KIBANA_PORT", "5601")),
    )


@bp.route("/analytics/status", methods=["GET"])
def analytics_status():
    """
    Kibana integration status
    ---
    tags:
      - Analytics
    summary: Check that Kibana answers and that the NEXORA dashboard is installed
    responses:
      200:
        description: Kibana and dashboard availability
    """
    kibana = dashboard = False
    try:
        kibana = requests.get(f"{kibana_url()}/api/status", timeout=5).ok
        if kibana:
            dashboard = requests.get(
                f"{kibana_url()}/api/saved_objects/dashboard/{DASHBOARD_ID}",
                timeout=5,
            ).ok
    except requests.RequestException:
        kibana = False

    return jsonify(kibana=kibana, dashboard=dashboard), 200
