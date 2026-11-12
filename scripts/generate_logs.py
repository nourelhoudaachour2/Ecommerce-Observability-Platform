#!/usr/bin/env python3
"""Génère des logs e-commerce simulés au format CSV et JSON (un objet par ligne)."""
import argparse
import csv
import json
import math
import random
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from faker import Faker

# (service, méthode, route, événement, poids, statut OK, statut erreur client, messages ok/client/serveur)
EVENTS = [
    ("auth-service", "POST", "/api/auth/login", "user_login", 12, 200, 401,
     ("User logged in", "Invalid credentials", "Authentication backend unavailable")),
    ("auth-service", "POST", "/api/auth/register", "user_register", 3, 201, 409,
     ("User account created", "Email already registered", "Failed to create user account")),
    ("catalog-service", "GET", "/api/products", "product_list", 25, 200, 400,
     ("Product list returned", "Invalid pagination parameters", "Catalog database timeout")),
    ("catalog-service", "GET", "/api/products/{id}", "product_view", 25, 200, 404,
     ("Product details returned", "Product not found", "Product lookup failed")),
    ("catalog-service", "GET", "/api/search", "product_search", 12, 200, 400,
     ("Search completed", "Empty or invalid search query", "Search index unavailable")),
    ("cart-service", "POST", "/api/cart/items", "add_to_cart", 10, 201, 422,
     ("Item added to cart", "Invalid item quantity", "Cart storage unavailable")),
    ("cart-service", "DELETE", "/api/cart/items/{id}", "remove_from_cart", 3, 200, 404,
     ("Item removed from cart", "Cart item not found", "Cart storage unavailable")),
    ("order-service", "POST", "/api/orders", "order_created", 5, 201, 422,
     ("Order created", "Cart is empty or invalid", "Order processing failed")),
    ("payment-service", "POST", "/api/payments", "payment_processed", 4, 200, 402,
     ("Payment accepted", "Payment declined by the bank", "Payment gateway timeout")),
    ("inventory-service", "GET", "/api/inventory/{id}", "stock_check", 4, 200, 409,
     ("Stock level checked", "Insufficient stock", "Inventory service unavailable")),
    ("shipping-service", "GET", "/api/shipping/{id}", "shipping_status", 3, 200, 404,
     ("Shipping status returned", "Shipment not found", "Carrier API unreachable")),
]

BASE_LATENCY_MS = {
    "auth-service": 120, "catalog-service": 80, "cart-service": 60,
    "order-service": 250, "payment-service": 400,
    "inventory-service": 50, "shipping-service": 180,
}
P_CLIENT_ERROR = {"payment_processed": 0.08, "user_login": 0.10}
P_SERVER_ERROR = {"payment_processed": 0.04}
DEFAULT_P_CLIENT, DEFAULT_P_SERVER = 0.05, 0.03

# Plus de trafic en soirée, moins la nuit
HOUR_WEIGHTS = [1, 1, 1, 1, 1, 2, 3, 5, 7, 8, 8, 9, 9, 8, 8, 8, 9, 10, 11, 12, 11, 8, 4, 2]
PAYMENT_METHODS = ["card", "paypal", "cash_on_delivery", "bank_transfer"]
COLUMNS = [
    "timestamp", "level", "service", "event", "message", "method", "endpoint",
    "status_code", "response_time_ms", "request_id", "user_id", "session_id",
    "ip_address", "user_agent", "product_id", "order_id", "amount", "currency",
    "payment_method",
]


def random_timestamp(start, days):
    day = start + timedelta(days=random.randrange(days))
    hour = random.choices(range(24), weights=HOUR_WEIGHTS)[0]
    return day + timedelta(
        hours=hour,
        minutes=random.randrange(60),
        seconds=random.randrange(60),
        milliseconds=random.randrange(1000),
    )


def build_row(ts, users):
    service, method, path, event, _, ok_status, client_status, messages = random.choices(
        EVENTS, weights=[e[4] for e in EVENTS]
    )[0]
    user = random.choice(users)

    roll = random.random()
    p_server = P_SERVER_ERROR.get(event, DEFAULT_P_SERVER)
    p_client = P_CLIENT_ERROR.get(event, DEFAULT_P_CLIENT)
    if roll < p_server:
        kind, status, level, message = "server", random.choice([500, 502, 503, 504]), "ERROR", messages[2]
    elif roll < p_server + p_client:
        kind, status, level, message = "client", client_status, "WARN", messages[1]
    else:
        kind, status, level, message = "ok", ok_status, "INFO", messages[0]

    latency = int(random.lognormvariate(math.log(BASE_LATENCY_MS[service]), 0.5))
    if kind == "server":
        latency *= 4
    elif kind == "client":
        latency = max(5, latency // 2)
    latency = max(5, min(latency, 30000))

    if kind == "ok" and latency > 1000:
        level, message = "WARN", f"{message} (slow response)"
    if kind == "ok" and event in ("product_list", "product_view", "stock_check") and random.random() < 0.15:
        level = "DEBUG"

    product_id = None
    if "{id}" in path or event == "add_to_cart":
        product_id = random.randint(1, 500)
    endpoint = path.replace("{id}", str(product_id)) if product_id else path

    order_id = amount = currency = payment_method = None
    if event in ("order_created", "payment_processed"):
        order_id = f"ORD-{random.randint(100000, 999999)}"
        amount = round(random.uniform(10, 1500), 2)
        currency = random.choice(["TND", "TND", "TND", "EUR"])
    if event == "payment_processed":
        payment_method = random.choice(PAYMENT_METHODS)

    return {
        "timestamp": ts.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "level": level,
        "service": service,
        "event": event,
        "message": message,
        "method": method,
        "endpoint": endpoint,
        "status_code": status,
        "response_time_ms": latency,
        "request_id": f"req_{random.getrandbits(64):016x}",
        "user_id": user["user_id"],
        "session_id": f"sess_{random.getrandbits(48):012x}",
        "ip_address": user["ip"],
        "user_agent": user["ua"],
        "product_id": product_id,
        "order_id": order_id,
        "amount": amount,
        "currency": currency,
        "payment_method": payment_method,
    }


def main():
    parser = argparse.ArgumentParser(description="Générateur de logs e-commerce (CSV + JSON)")
    parser.add_argument("--count", type=int, default=5000, help="nombre de logs (défaut : 5000)")
    parser.add_argument("--days", type=int, default=7, help="jours couverts, jusqu'à hier (défaut : 7)")
    parser.add_argument("--seed", type=int, default=42, help="graine aléatoire (défaut : 42)")
    parser.add_argument("--users", type=int, default=300, help="nombre d'utilisateurs simulés")
    parser.add_argument("--output-dir", default="data", help="dossier de sortie (défaut : data)")
    args = parser.parse_args()

    random.seed(args.seed)
    Faker.seed(args.seed)
    fake = Faker()

    users = [
        {"user_id": f"user_{i:05d}", "ip": fake.ipv4_public(), "ua": fake.user_agent()}
        for i in range(args.users)
    ]
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    start = today - timedelta(days=args.days)

    timestamps = sorted(random_timestamp(start, args.days) for _ in range(args.count))
    rows = [build_row(ts, users) for ts in timestamps]

    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    csv_path = out / "ecommerce_logs.csv"
    json_path = out / "ecommerce_logs.json"

    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: ("" if v is None else v) for k, v in row.items()})

    with json_path.open("w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps({k: v for k, v in row.items() if v is not None}, ensure_ascii=False) + "\n")

    levels = Counter(r["level"] for r in rows)
    print(f"{len(rows)} logs générés ({rows[0]['timestamp']} -> {rows[-1]['timestamp']})")
    print("Niveaux :", dict(levels))
    print(f"Fichiers : {csv_path}, {json_path}")


if __name__ == "__main__":
    main()
