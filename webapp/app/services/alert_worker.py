import os
import time
import logging
import signal

from app import create_app
from app.services.alert_engine import evaluate_alerts

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s"
)

logger = logging.getLogger("nexora.alert_worker")

INTERVAL = max(
    10, int(os.getenv("ALERT_INTERVAL_SECONDS", "60"))
)

running = True


def stop_worker(signum, frame):
    global running
    running = False
    logger.info("Alert Worker stopping")


signal.signal(signal.SIGTERM, stop_worker)
signal.signal(signal.SIGINT, stop_worker)


def main():
    app = create_app()

    logger.info("NEXORA Alert Worker started")
    logger.info("Evaluation interval: %s seconds", INTERVAL)

    try:
        with app.app_context():
            while running:
                try:
                    result = evaluate_alerts(
                        app.config["ES_URL"],
                        app.extensions["mongo_db"]
                    )

                    logger.info(
                        "Evaluation completed | "
                        "Logs: %s | Rules: %s | "
                        "New alerts: %s | Total alerts: %s",
                        result["logs_analyzed"],
                        result["rules_evaluated"],
                        result["alerts_created"],
                        result["total_alerts"]
                    )

                    if result["invalid_rules"]:
                        logger.warning(
                            "Invalid rules: %s",
                            result["invalid_rules"]
                        )

                except Exception:
                    logger.exception("Alert evaluation failed")

                deadline = time.monotonic() + INTERVAL

                while running and time.monotonic() < deadline:
                    time.sleep(1)

    finally:
        app.extensions["mongo_client"].close()
        logger.info("Alert Worker stopped")


if __name__ == "__main__":
    main()
