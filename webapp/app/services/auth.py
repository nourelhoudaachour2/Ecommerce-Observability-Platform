"""Authentification et roles de NEXORA.

- Utilisateurs : MongoDB, collection `users` (mots de passe haches).
- Sessions et limite de tentatives : Redis.
- Roles : admin (tout), analyst (operations), viewer (lecture seule).
"""
import logging
import os
import re
import secrets
from datetime import datetime, timezone

import redis
from bson import ObjectId
from flask import current_app, jsonify, redirect, request, url_for
from flask_login import LoginManager, UserMixin, current_user
from pymongo.errors import DuplicateKeyError
from werkzeug.security import check_password_hash, generate_password_hash

logger = logging.getLogger(__name__)

ROLES = ("admin", "analyst", "viewer")
MIN_PASSWORD_LENGTH = 8
MAX_ATTEMPTS = 5
LOCK_SECONDS = 15 * 60
EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")

# Endpoints accessibles sans connexion
PUBLIC = {"auth.login", "main.health", "static"}
# Endpoints ouverts a tous les utilisateurs connectes, meme en ecriture
ALL_ROLES = {
    "auth.logout", "auth.change_password",
    "search.advanced_search_logs", "search.export_logs",
    "dashboards.save_dashboard", "dashboards.reset_dashboard",
}
# Seuls endpoints autorises tant que le mot de passe provisoire n'est pas change
BEFORE_PASSWORD_CHANGE = {"auth.change_password", "auth.logout"}

login_manager = LoginManager()
# Hash factice : la reponse prend le meme temps que l'email existe ou non
_DUMMY_HASH = generate_password_hash(secrets.token_hex(16))


class User(UserMixin):
    def __init__(self, document):
        self.document = document
        self.id = str(document["_id"])
        self.email = document["email"]
        self.name = document["name"]
        self.role = document["role"]
        self.must_change_password = document.get("must_change_password", False)

    @property
    def is_active(self):
        return self.document.get("active", True)

    @property
    def is_admin(self):
        return self.role == "admin"

    def get_id(self):
        # La version change avec le mot de passe : les anciennes sessions sont fermees
        return f"{self.id}:{self.document.get('auth_version', 1)}"


def users():
    return current_app.extensions["mongo_db"]["users"]


def redis_client():
    return redis.Redis(
        host=current_app.config["REDIS_HOST"],
        port=current_app.config["REDIS_PORT"],
        socket_connect_timeout=2,
    )


def normalize_email(value):
    return value.strip().lower() if isinstance(value, str) else ""


def password_error(password):
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must contain at least {MIN_PASSWORD_LENGTH} characters."
    if len(password) > 128:
        return "Password is too long."
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        return "Password must contain at least one letter and one number."
    return None


def ensure_admin():
    """Cree le premier administrateur a partir de ADMIN_EMAIL et ADMIN_PASSWORD."""
    collection = users()
    collection.create_index("email", unique=True)
    if collection.count_documents({}, limit=1):
        return
    email = normalize_email(os.getenv("ADMIN_EMAIL"))
    password = os.getenv("ADMIN_PASSWORD", "")
    if not email or not password:
        logger.error("No user exists. Set ADMIN_EMAIL and ADMIN_PASSWORD in .env")
        return
    try:
        create_user(email, "Nexora Admin", "admin", password)
        logger.info("First administrator created")
    except DuplicateKeyError:
        pass  # un autre worker vient de le creer


def create_user(email, name, role, password):
    document = {
        "email": email,
        "name": name,
        "role": role,
        "password_hash": generate_password_hash(password),
        "active": True,
        "must_change_password": True,
        "auth_version": 1,
        "created_at": datetime.now(timezone.utc),
        "last_login": None,
    }
    document["_id"] = users().insert_one(document).inserted_id
    return document


def set_password(user_id, password, must_change):
    users().update_one(
        {"_id": ObjectId(user_id)},
        {
            "$set": {
                "password_hash": generate_password_hash(password),
                "must_change_password": must_change,
            },
            "$inc": {"auth_version": 1},
        },
    )


def authenticate(email, password):
    """Retourne (User, None) ou (None, message d'erreur)."""
    email = normalize_email(email)
    key = f"login_failures:{email}:{request.remote_addr}"
    client = redis_client()

    if int(client.get(key) or 0) >= MAX_ATTEMPTS:
        return None, "Too many attempts. Try again in 15 minutes."

    document = users().find_one({"email": email}) if email else None
    stored = document["password_hash"] if document else _DUMMY_HASH
    valid = check_password_hash(stored, password or "")

    if not document or not valid or not document.get("active", True):
        client.incr(key)
        client.expire(key, LOCK_SECONDS)
        return None, "Incorrect email or password."

    client.delete(key)
    return User(document), None


@login_manager.user_loader
def load_user(session_id):
    user_id, _, version = session_id.partition(":")
    if not ObjectId.is_valid(user_id):
        return None
    document = users().find_one({"_id": ObjectId(user_id)})
    if not document or str(document.get("auth_version", 1)) != version:
        return None
    user = User(document)
    return user if user.is_active else None


@login_manager.request_loader
def load_user_from_request(req):
    """HTTP Basic, pour les scripts et curl : curl -u email:motdepasse ..."""
    credentials = req.authorization
    if not credentials or credentials.type != "basic":
        return None
    user, _ = authenticate(credentials.username, credentials.password)
    return user


def is_allowed(role, endpoint, method):
    blueprint = endpoint.split(".")[0]
    if endpoint in ALL_ROLES:
        return True
    if blueprint == "users":
        return role == "admin"
    if role in ("admin", "analyst"):
        return True
    return role == "viewer" and method in ("GET", "HEAD", "OPTIONS")


def access_error():
    """None si la requete est autorisee, sinon la reponse a renvoyer."""
    endpoint = request.endpoint
    if endpoint is None or endpoint in PUBLIC:
        return None

    wants_page = (
        request.method == "GET"
        and request.accept_mimetypes.best_match(
            ["application/json", "text/html"], default="application/json"
        ) == "text/html"
    )

    if not current_user.is_authenticated:
        if wants_page:
            return redirect(url_for("auth.login", next=request.full_path.rstrip("?")))
        return jsonify(error="Authentication required"), 401

    if current_user.must_change_password and endpoint not in BEFORE_PASSWORD_CHANGE:
        if wants_page:
            return redirect(url_for("auth.change_password"))
        return jsonify(error="Change your temporary password first"), 403

    if not is_allowed(current_user.role, endpoint, request.method):
        if wants_page:
            return redirect(url_for("main.dashboard"))
        return jsonify(error="Your role does not allow this action"), 403

    return None
