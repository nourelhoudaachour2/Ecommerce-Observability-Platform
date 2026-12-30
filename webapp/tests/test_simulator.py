from unittest.mock import patch

from app import create_app


def simulate(service):
    """Lance le simulateur sans Kafka et retourne les logs publies."""
    sent = []
    with patch(
        "app.services.kafka.producer.publish_logs",
        side_effect=lambda logs: sent.extend(logs) or len(logs),
    ):
        response = create_app().test_client().post(
            "/simulator/batch", json={"count": 20, "services": [service]}
        )
    assert response.status_code == 200
    return sent


def test_payment_logs_have_business_fields():
    for log in simulate("payment-service"):
        assert log["payment_method"] in {
            "card", "paypal", "cash_on_delivery", "bank_transfer"
        }
        assert log["currency"] == "TND"
        assert log["order_id"].startswith("ORD-")
        assert log["endpoint"] == "/api/payments"


def test_catalog_logs_have_a_product():
    logs = simulate("catalog-service")
    assert all(1 <= log["product_id"] <= 500 for log in logs)
    assert len({log["request_id"] for log in logs}) == len(logs)


def test_auth_logs_have_no_product_or_payment():
    for log in simulate("auth-service"):
        assert "product_id" not in log
        assert "payment_method" not in log
