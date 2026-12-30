from unittest.mock import patch

import pytest

from app.services.auth import access_error as auth_access_error

ADMIN = "admin@example.com"
BLOCKS = [
    {"id": "errors"},
    {"id": "top-errors", "service": "payment-service", "period": "24h"},
    {"id": "health"},
]


def sign_in(client, email, first, chosen="ChosenPass2"):
    client.post("/login", data={"email": email, "password": first})
    client.post("/change-password", data={
        "current": first, "new": chosen, "confirm": chosen
    })
    return client


@pytest.fixture
def clients(auth_app, monkeypatch):
    """Un administrateur et un viewer connectes, avec le vrai controle d'acces."""
    from app.services import auth
    monkeypatch.setattr(auth, "access_error", auth_access_error)
    admin = sign_in(auth_app.test_client(), ADMIN, "FirstPass1")
    admin.post("/api/users", json={
        "email": "viewer@example.com", "name": "Test Viewer",
        "role": "viewer", "password": "TempPass1",
    })
    return admin, sign_in(auth_app.test_client(), "viewer@example.com", "TempPass1")


def save(client, blocks):
    return client.put("/api/dashboard", json={"blocks": blocks})


def test_login_is_required(auth_app, monkeypatch):
    monkeypatch.setattr("app.services.auth.access_error", auth_access_error)
    assert auth_app.test_client().get("/api/dashboard").status_code == 401


def test_standard_dashboard_by_default(clients):
    assert clients[0].get("/api/dashboard").json == {"blocks": None}


def test_each_user_has_their_own_dashboard(clients):
    admin, viewer = clients
    assert save(viewer, BLOCKS).status_code == 200
    assert viewer.get("/api/dashboard").json["blocks"] == BLOCKS
    assert admin.get("/api/dashboard").json["blocks"] is None


def test_reset_restores_the_standard_dashboard(clients):
    save(clients[1], BLOCKS)
    assert clients[1].delete("/api/dashboard").status_code == 204
    assert clients[1].get("/api/dashboard").json["blocks"] is None


@pytest.mark.parametrize("blocks", [
    None, [], ["errors"], [{"id": "unknown"}], [{"id": ["errors"]}],
    [{"id": "errors"}, {"id": "errors"}],
    [{"id": "top-errors", "period": "1y"}], [{"id": "top-errors", "period": ["7d"]}],
    [{"id": "top-errors", "service": "<script>"}], [{"id": "top-errors", "service": 5}],
])
def test_invalid_blocks_are_refused(clients, blocks):
    save(clients[0], BLOCKS)
    assert save(clients[0], blocks).status_code == 400
    assert clients[0].get("/api/dashboard").json["blocks"] == BLOCKS


@pytest.mark.parametrize("name, bucket, value", [
    ("top-errors", {"key": "payment_processed", "doc_count": 17}, 17),
    ("logs-over-time", {"key": 1767052800000, "doc_count": 4}, 4),
    ("payments", {"key": "card", "doc_count": 98}, 98),
    ("service-response-time",
     {"key": "cart-service", "doc_count": 9, "average": {"value": 81.5}}, 81.5),
])
def test_block_data(clients, name, bucket, value):
    with patch("app.routes.dashboards.Elasticsearch") as es:
        search = es.return_value.search
        search.return_value = {
            "hits": {"total": {"value": 100}},
            "aggregations": {"items": {"buckets": [bucket]}, "failed": {"doc_count": 2}},
        }
        response = clients[1].get(
            f"/api/dashboard/blocks/{name}?service=payment-service&period=30d"
        )
    assert response.status_code == 200
    assert response.json["items"] == [{"label": bucket["key"], "value": value}]
    conditions = search.call_args.kwargs["body"]["query"]["bool"]["filter"]
    assert conditions[0]["range"]["timestamp"]["gte"] == "now-30d"
    filtered = {"term": {"service": "payment-service"}} in conditions
    assert filtered == (name in ("top-errors", "logs-over-time"))


def test_unknown_block_and_invalid_period(clients):
    assert clients[0].get("/api/dashboard/blocks/other").status_code == 404
    response = clients[0].get("/api/dashboard/blocks/payments?period=1y")
    assert response.status_code == 400


def test_elasticsearch_down(clients):
    from elasticsearch import ConnectionError
    with patch("app.routes.dashboards.Elasticsearch") as es:
        es.return_value.search.side_effect = ConnectionError("down")
        assert clients[0].get("/api/dashboard/blocks/payments").status_code == 503
