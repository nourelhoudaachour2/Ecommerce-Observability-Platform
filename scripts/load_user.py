"""Cree ou supprime l'utilisateur provisoire du test de charge (lance par load_test.sh)."""
import os
import sys

from app import create_app
from app.services import auth

EMAIL = "load-test@example.com"

app = create_app()
with app.app_context():
    database = app.extensions["mongo_db"]
    auth.users().delete_one({"email": EMAIL})
    database["search_history"].delete_many({"user": EMAIL})
    if sys.argv[1] == "create":
        user = auth.create_user(EMAIL, "Load Test", "viewer", os.environ["LOAD_PASSWORD"])
        auth.users().update_one({"_id": user["_id"]}, {"$set": {"must_change_password": False}})
