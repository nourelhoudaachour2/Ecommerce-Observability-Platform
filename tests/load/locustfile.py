"""Test de charge : des utilisateurs qui consultent NEXORA en meme temps (voir scripts/load_test.sh)."""
import os
import random

import requests
from locust import HttpUser, between, events, task

cookies = {}


@events.test_start.add_listener
def sign_in(environment, **_):
    """Une seule connexion : on mesure les pages, pas le calcul du mot de passe."""
    session = requests.Session()
    response = session.post(
        f"{environment.host}/login",
        data={"email": os.environ["LOAD_EMAIL"], "password": os.environ["LOAD_PASSWORD"]},
        timeout=30,
    )
    if not response.url.endswith("/dashboard"):
        print("Login refused: the load test cannot start")
        environment.runner.quit()
    cookies.update(session.cookies.get_dict())


class Visitor(HttpUser):
    wait_time = between(1, 3)

    def on_start(self):
        self.client.cookies.update(cookies)

    @task(4)
    def dashboard(self):
        self.client.get("/dashboard", headers={"Accept": "text/html"}, name="Dashboard page")
        self.client.get("/stats", name="Dashboard statistics")

    @task(4)
    def browse_logs(self):
        self.client.get(
            "/logs", params={"page": random.randint(1, 20), "per_page": 12}, name="Logs Explorer"
        )

    @task(3)
    def search_logs(self):
        word = random.choice(("payment", "order", "stock", "timeout", "login"))
        self.client.get("/logs", params={"q": word, "per_page": 12}, name="Search")

    @task(2)
    def alerts(self):
        self.client.get("/alert-events", params={"per_page": 10}, name="Alerts")

    @task(1)
    def machine_learning(self):
        self.client.get("/api/ml/summary", name="Machine Learning")
