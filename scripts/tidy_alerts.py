"""Releve les seuils des regles trop sensibles, puis classe leurs anciennes alertes.

Aucune alerte n'est supprimee : elles passent dans l'onglet Alert History.
    docker compose exec -T webapp python - < scripts/tidy_alerts.py
"""
from datetime import datetime, timezone

from app import create_app
from app.services.alert_engine import evaluate_alerts


def new_condition(condition):
    """Nouvelle condition d'une regle restee sur les reglages d'origine, sinon None."""
    if condition.get("window_minutes", 5) != 5:
        return None
    if condition.get("type") == "error_rate" and condition.get("threshold") == 5:
        return {**condition, "threshold": 20, "window_minutes": 60}
    if condition.get("type", "match") == "match" and condition.get("threshold", 1) == 1:
        return {**condition, "threshold": 3, "window_minutes": 60}
    return None


def tidy(db, es_url):
    now = datetime.now(timezone.utc)
    changed, closed = 0, 0
    for rule in list(db["alerts"].find()):
        condition = new_condition(rule["condition"])
        if condition:
            db["alerts"].update_one(
                {"_id": rule["_id"]}, {"$set": {"condition": condition, "updated_at": now}}
            )
            changed += 1
    evaluate_alerts(es_url, db)

    for rule in db["alerts"].find():
        # Sans status_updated_at : ce classement ne compte pas dans le temps moyen de resolution
        closed += db["alert_events"].update_many(
            {"rule_id": str(rule["_id"]), "status": "active",
             "condition": {"$ne": rule["condition"]}},
            {"$set": {"status": "resolved"}, "$push": {"status_history": {
                "status": "resolved (rule threshold raised)", "timestamp": now.isoformat(),
                "by": "NEXORA",
            }}},
        ).modified_count
    events = db["alert_events"]
    print(f"Rules updated          : {changed}")
    print(f"Moved to Alert History : {closed}")
    print(f"Still active           : {events.count_documents({'status': 'active'})}")
    print(f"Total, nothing deleted : {events.count_documents({})}")


if __name__ == "__main__":
    app = create_app()
    with app.app_context():
        tidy(app.extensions["mongo_db"], app.config["ES_URL"])
