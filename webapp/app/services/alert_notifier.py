"""Envoi des alertes sur Discord, et escalade de celles que personne ne traite."""
import logging
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import requests

logger = logging.getLogger(__name__)

LEVELS = ("info", "warning", "high", "critical")
COLORS = {"info": 0x3B82F6, "warning": 0xFCD34D, "high": 0xFB923C, "critical": 0xF5164E}
DISCORD_HOSTS = ("discord.com", "discordapp.com")
ATTEMPTS = 3
PER_MESSAGE = 10  # limite de Discord
RECENT = timedelta(hours=24)
QUIET = timedelta(minutes=15)  # une seule notification par regle et service
ESCALATION = ((3, timedelta(hours=1)), (2, timedelta(minutes=15)))


class NotificationError(Exception):
    """Discord a refuse le message ou n'a pas repondu."""


def discord_ready(config):
    address = urlparse(config.get("DISCORD_WEBHOOK_URL") or "")
    return (
        address.scheme == "https" and address.hostname in DISCORD_HOSTS
        and address.path.startswith("/api/webhooks/")
    )


def post_to_discord(config, payload):
    """Envoie un message, avec 3 essais. L'adresse du webhook n'apparait jamais dans les logs."""
    reason = "no answer"
    for attempt in range(ATTEMPTS):
        wait = 2 ** attempt
        try:
            response = requests.post(config["DISCORD_WEBHOOK_URL"], json=payload, timeout=10)
        except requests.RequestException as error:
            reason = type(error).__name__
        else:
            if response.ok:
                return
            reason = f"HTTP {response.status_code}"
            if response.status_code == 429:
                try:
                    wait = min(30.0, float(response.headers.get("Retry-After", wait)))
                except ValueError:
                    pass
            elif response.status_code < 500:
                break  # message ou adresse refuses : inutile d'insister
        if attempt < ATTEMPTS - 1:
            time.sleep(wait)
    raise NotificationError(f"Discord did not accept the message ({reason}).")


def embed(alert, config, level=None):
    title = f"{alert['severity'].upper()}: {alert['rule_name']}"
    if level:
        title = f"Level {level}, not resolved. {title}"
    last_seen = alert["last_seen"]
    if last_seen.tzinfo is None:
        last_seen = last_seen.replace(tzinfo=timezone.utc)
    return {
        "title": title[:256],
        "description": str(alert["message"])[:2000],
        "url": config["PUBLIC_URL"] + "/alerts-page",
        "color": COLORS.get(alert["severity"], COLORS["info"]),
        "fields": [
            {"name": "Service", "value": str(alert["service"]), "inline": True},
            {"name": "Observed", "value": f"{alert['observed_value']} {alert['unit']}",
             "inline": True},
            {"name": "Window", "value": f"{alert['window_minutes']} min", "inline": True},
        ],
        "timestamp": last_seen.isoformat(),
        "footer": {"text": "NEXORA"},
    }


def send(config, embeds):
    for start in range(0, len(embeds), PER_MESSAGE):
        post_to_discord(config, {
            "username": "NEXORA", "allowed_mentions": {"parse": []},
            "embeds": embeds[start:start + PER_MESSAGE],
        })


def send_test(config, name):
    post_to_discord(config, {
        "username": "NEXORA", "allowed_mentions": {"parse": []},
        "embeds": [{
            "title": "Test message", "description": f"Discord notifications work. Sent by {name}.",
            "color": 0x76882A, "footer": {"text": "NEXORA"},
        }],
    })


def start_date(db, now):
    """Les alertes d'avant la mise en service ne sont ni envoyees ni escaladees."""
    state = db["notification_state"].find_one_and_update(
        {"_id": "alerts"}, {"$setOnInsert": {"since": now}}, upsert=True, return_document=True
    )
    return state["since"]


def awake(now):
    return {"$or": [{"snoozed_until": None}, {"snoozed_until": {"$lte": now}}]}


def severities(config):
    minimum = config["NOTIFY_MIN_SEVERITY"]
    return LEVELS[LEVELS.index(minimum):] if minimum in LEVELS else LEVELS[2:]


def notify_new_alerts(db, config, now=None):
    """Envoie les nouvelles alertes ; renvoie le nombre d'alertes envoyees."""
    now = now or datetime.now(timezone.utc)
    since = start_date(db, now)
    if not discord_ready(config):
        return 0
    events = db["alert_events"]
    waiting = list(events.find({
        "notified_at": None, "status": "active", "created_at": {"$gte": since},
        "last_seen": {"$gte": now - RECENT}, "severity": {"$in": list(severities(config))},
        **awake(now),
    }).sort("last_seen", -1))

    chosen, used = [], set()
    for alert in waiting:
        key = alert["rule_id"], alert["service"]
        quiet = key in used or events.find_one({
            "rule_id": key[0], "service": key[1], "notified_at": {"$gte": now - QUIET}
        })
        used.add(key)
        if not quiet:
            chosen.append(alert)
    if chosen:
        send(config, [embed(alert, config) for alert in chosen])
    # Les alertes proches d'une alerte deja envoyee sont marquees sans etre repetees
    for alert in waiting:
        sent = alert in chosen
        events.update_one({"_id": alert["_id"]}, {"$set": {
            "notified_at": now if sent else datetime(1970, 1, 1, tzinfo=timezone.utc),
            "notified": sent,
        }})
    return len(chosen)


def escalate(db, config, now=None):
    """Niveau 2 apres 15 minutes, niveau 3 apres 1 heure : la gravite monte d'un cran."""
    now = now or datetime.now(timezone.utc)
    since, events, raised = start_date(db, now), db["alert_events"], []
    for level, delay in ESCALATION:
        for alert in events.find({
            "status": "active", "created_at": {"$gte": since, "$lte": now - delay},
            "last_seen": {"$gte": now - RECENT}, "severity": {"$in": list(severities(config))},
            "$and": [
                awake(now),
                {"$or": [{"escalation_level": None}, {"escalation_level": {"$lt": level}}]},
            ],
        }):
            index = min(LEVELS.index(alert["severity"]) + 1, len(LEVELS) - 1)
            alert["severity"] = LEVELS[index]
            events.update_one({"_id": alert["_id"]}, {
                "$set": {"severity": alert["severity"], "escalation_level": level},
                "$push": {"status_history": {
                    "status": f"escalated to level {level}", "timestamp": now.isoformat(),
                    "by": "NEXORA",
                }},
            })
            if alert.get("notified"):
                raised.append((alert, level))
    if raised and discord_ready(config):
        send(config, [embed(alert, config, level) for alert, level in raised])
    return len(raised)
