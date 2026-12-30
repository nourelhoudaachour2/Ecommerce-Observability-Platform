"""Connexion, deconnexion et changement de mot de passe."""
from datetime import datetime, timezone
from urllib.parse import urlsplit

import redis
from bson import ObjectId
from flask import (
    Blueprint, current_app, redirect, render_template, request, session, url_for
)
from flask_login import current_user, login_user, logout_user
from pymongo.errors import PyMongoError
from werkzeug.security import check_password_hash

from ..services import auth

bp = Blueprint("auth", __name__)


def safe_next(target):
    """N'accepte qu'un chemin interne, pour eviter une redirection vers un autre site."""
    if not target or not target.startswith("/") or target.startswith(("//", "/\\")):
        return None
    parts = urlsplit(target)
    return target if not parts.scheme and not parts.netloc else None


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))

    error, status = None, 200
    email = request.form.get("email", "")
    try:
        auth.ensure_admin()
        if request.method == "POST":
            user, error = auth.authenticate(email, request.form.get("password", ""))
            if user:
                session.clear()
                session.permanent = request.form.get("remember") == "on"
                login_user(user)
                # Nouvel identifiant de session, pour eviter la fixation de session
                current_app.session_interface.regenerate(session)
                auth.users().update_one(
                    {"_id": ObjectId(user.id)},
                    {"$set": {"last_login": datetime.now(timezone.utc)}},
                )
                if user.must_change_password:
                    return redirect(url_for("auth.change_password"))
                return redirect(
                    safe_next(request.args.get("next")) or url_for("main.dashboard")
                )
            status = 401
    except (PyMongoError, redis.RedisError):
        current_app.logger.exception("Login failed: MongoDB or Redis unavailable")
        error, status = "Service unavailable. Try again in a moment.", 503

    return render_template("login.html", error=error, email=email), status


@bp.route("/logout", methods=["POST"])
def logout():
    logout_user()
    session.clear()
    return redirect(url_for("auth.login"))


@bp.route("/change-password", methods=["GET", "POST"])
def change_password():
    error = None
    if request.method == "POST":
        current = request.form.get("current", "")
        new = request.form.get("new", "")
        if not check_password_hash(current_user.document["password_hash"], current):
            error = "Current password is incorrect."
        elif new != request.form.get("confirm", ""):
            error = "The two new passwords do not match."
        elif new == current:
            error = "Choose a password different from the current one."
        else:
            error = auth.password_error(new)

        if not error:
            user_id = current_user.id
            auth.set_password(user_id, new, must_change=False)
            document = auth.users().find_one({"_id": ObjectId(user_id)})
            login_user(auth.User(document))
            return redirect(url_for("main.dashboard"))

    return render_template("change_password.html", error=error), 400 if error else 200
