import base64
import json
import os
import urllib.request
import urllib.error

API_URL = "http://localhost:5000/alerts"

# Compte admin ou analyst : NEXORA_EMAIL=... NEXORA_PASSWORD=... python3 scripts/seed_alert_rules.py
AUTH = "Basic " + base64.b64encode(
    f"{os.getenv('NEXORA_EMAIL', '')}:{os.getenv('NEXORA_PASSWORD', '')}".encode()
).decode()

# Une regle se declenche a partir de 3 logs en une heure, pour eviter une alerte par erreur isolee
REPEATED = {"threshold": 3, "window_minutes": 60}

RULES = [
    ("Server Error", "Detect HTTP 500 errors",
     {"status_code": 500, "severity": "critical"}),

    ("Payment Failure", "Detect payment service errors",
     {"service": "payment-service", "level": "ERROR",
      "severity": "critical"}),

    ("Gateway Timeout", "Detect HTTP 504 errors",
     {"status_code": 504, "severity": "critical"}),

    ("Service Unavailable", "Detect HTTP 503 errors",
     {"status_code": 503, "severity": "critical"}),

    ("Bad Gateway", "Detect HTTP 502 errors",
     {"status_code": 502, "severity": "critical"}),

    ("High Error Rate", "Detect abnormal error rates",
     {"type": "error_rate", "threshold": 20,
      "window_minutes": 60, "severity": "high"}),

    ("Slow Response", "Detect excessive response times",
     {"response_time_ms": {"gt": 500},
      "severity": "high"}),

    ("Authentication Failure", "Detect unauthorized requests",
     {"status_code": 401, "severity": "warning"}),

    ("Product Not Found", "Detect missing catalog resources",
     {"status_code": 404, "service": "catalog-service",
      "severity": "warning"}),

    ("Invalid Request", "Detect HTTP 400 errors",
     {"status_code": 400, "severity": "warning"}),

    ("Payment Required", "Detect HTTP 402 errors",
     {"status_code": 402, "severity": "warning"}),

    ("Order Conflict", "Detect order conflicts",
     {"status_code": 409, "service": "order-service",
      "severity": "warning"}),

    ("Validation Error", "Detect HTTP 422 errors",
     {"status_code": 422, "severity": "warning"}),

    ("Application Warning", "Detect application warnings",
     {"level": "WARN", "severity": "warning"}),
]


def main():
    with urllib.request.urlopen(
        urllib.request.Request(API_URL, headers={"Authorization": AUTH}), timeout=15
    ) as response:
        existing = json.load(response)["alerts"]

    existing_names = {
        alert["name"].strip().casefold()
        for alert in existing
    }

    created = 0
    skipped = 0
    failed = 0

    print("\nNEXORA - ALERT RULES INITIALIZATION\n")

    for name, description, condition in RULES:

        if name.casefold() in existing_names:
            print(f"[SKIPPED] {name}")
            skipped += 1
            continue

        payload = {
            "name": name,
            "description": description,
            "condition": {**REPEATED, **condition},
            "enabled": True
        }

        request = urllib.request.Request(
            API_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": AUTH},
            method="POST"
        )

        try:
            with urllib.request.urlopen(
                request, timeout=15
            ) as response:
                if response.status != 201:
                    raise RuntimeError(
                        f"Unexpected status: {response.status}"
                    )

            print(f"[CREATED] {name}")
            existing_names.add(name.casefold())
            created += 1

        except Exception as error:
            print(f"[FAILED] {name}: {error}")
            failed += 1

    print("\n" + "=" * 45)
    print(f"Rules created : {created}")
    print(f"Rules skipped : {skipped}")
    print(f"Rules failed  : {failed}")
    print("=" * 45)

    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
