"""Gestion des utilisateurs, reservee aux administrateurs."""
from bson import ObjectId
from flask import Blueprint, jsonify, render_template, request
from flask_login import current_user
from pymongo.errors import DuplicateKeyError

from ..services import auth

bp = Blueprint("users", __name__)


def serialize(document):
    def date(value):
        return value.isoformat() if value else None

    return {
        "id": str(document["_id"]),
        "email": document["email"],
        "name": document["name"],
        "role": document["role"],
        "active": document.get("active", True),
        "must_change_password": document.get("must_change_password", False),
        "created_at": date(document.get("created_at")),
        "last_login": date(document.get("last_login")),
        "is_me": str(document["_id"]) == current_user.id,
    }


def find(user_id):
    if not ObjectId.is_valid(user_id):
        return None
    return auth.users().find_one({"_id": ObjectId(user_id)})


@bp.route("/users", methods=["GET"])
def users_page():
    return render_template("users.html")


@bp.route("/api/users", methods=["GET"])
def list_users():
    """
    List users
    ---
    tags:
      - Users
    summary: List all users (admin only)
    responses:
      200:
        description: Users, without password data
      401:
        description: Not signed in
      403:
        description: Admin role required
    """
    documents = auth.users().find().sort("created_at", 1)
    return jsonify(users=[serialize(d) for d in documents]), 200


@bp.route("/api/users", methods=["POST"])
def add_user():
    """
    Add a user
    ---
    tags:
      - Users
    summary: Add a user with a temporary password (admin only)
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required: [email, name, role, password]
          properties:
            email:
              type: string
              example: analyst@example.com
            name:
              type: string
              example: Sami Ben Ali
            role:
              type: string
              enum: [admin, analyst, viewer]
            password:
              type: string
              description: Temporary password, changed by the user at first sign-in
    responses:
      201:
        description: User added
      400:
        description: Invalid data
      409:
        description: Email already used
    """
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="A JSON object is required"), 400

    email = auth.normalize_email(data.get("email"))
    name = data["name"].strip() if isinstance(data.get("name"), str) else ""
    role = data.get("role")

    if not auth.EMAIL_PATTERN.fullmatch(email) or len(email) > 254:
        return jsonify(error="Enter a valid email address."), 400
    if not 2 <= len(name) <= 80:
        return jsonify(error="Name must contain 2 to 80 characters."), 400
    if role not in auth.ROLES:
        return jsonify(error="Choose a valid role."), 400
    error = auth.password_error(data.get("password"))
    if error:
        return jsonify(error=error), 400

    try:
        document = auth.create_user(email, name, role, data["password"])
    except DuplicateKeyError:
        return jsonify(error="This email is already used."), 409
    return jsonify(serialize(document)), 201


@bp.route("/api/users/<user_id>", methods=["PATCH"])
def update_user(user_id):
    """
    Update a user
    ---
    tags:
      - Users
    summary: Change role, active state or reset the password (admin only)
    parameters:
      - in: path
        name: user_id
        type: string
        required: true
      - in: body
        name: body
        required: true
        schema:
          type: object
          properties:
            role:
              type: string
              enum: [admin, analyst, viewer]
            active:
              type: boolean
            password:
              type: string
              description: New temporary password
    responses:
      200:
        description: User updated
      400:
        description: Invalid data, or change on your own account
      404:
        description: User not found
    """
    document = find(user_id)
    if not document:
        return jsonify(error="User not found"), 404
    if str(document["_id"]) == current_user.id:
        return jsonify(error="You cannot change your own account here."), 400

    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not data or set(data) - {"role", "active", "password"}:
        return jsonify(error="Invalid data"), 400
    if "role" in data and data["role"] not in auth.ROLES:
        return jsonify(error="Choose a valid role."), 400
    if "active" in data and type(data["active"]) is not bool:
        return jsonify(error="active must be a boolean"), 400
    if "password" in data:
        error = auth.password_error(data["password"])
        if error:
            return jsonify(error=error), 400

    changes = {key: data[key] for key in ("role", "active") if key in data}
    if changes:
        auth.users().update_one({"_id": document["_id"]}, {"$set": changes})
    if "password" in data:
        auth.set_password(user_id, data["password"], must_change=True)
    return jsonify(serialize(find(user_id))), 200


@bp.route("/api/users/<user_id>", methods=["DELETE"])
def delete_user(user_id):
    """
    Delete a user
    ---
    tags:
      - Users
    summary: Delete a user (admin only)
    parameters:
      - in: path
        name: user_id
        type: string
        required: true
    responses:
      204:
        description: User deleted
      400:
        description: You cannot delete your own account
      404:
        description: User not found
    """
    document = find(user_id)
    if not document:
        return jsonify(error="User not found"), 404
    if str(document["_id"]) == current_user.id:
        return jsonify(error="You cannot delete your own account."), 400
    auth.users().delete_one({"_id": document["_id"]})
    return "", 204
