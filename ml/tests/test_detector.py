import random
from datetime import datetime, timedelta, timezone

import pytest

from detector import ALL, AnomalyDetector, NotEnoughData, buckets_from_logs, group_incidents

START = datetime(2026, 12, 1, tzinfo=timezone.utc)


def traffic(days=14, skip=(), extra=()):
    """Trafic regulier : 20 logs par heure entre 8 h et 22 h, 2 la nuit, 3 % d'erreurs."""
    rng, logs = random.Random(1), []
    for hour in range(days * 24):
        begin = START + timedelta(hours=hour)
        if hour in skip:
            continue
        for _ in range(rng.randint(16, 24) if 8 <= begin.hour < 22 else 2):
            logs.append(log(begin, rng, rng.choice(["cart-service", "payment-service"])))
    return logs + list(extra)


def log(begin, rng, service, level=None, latency=None):
    return {
        "timestamp": (begin + timedelta(seconds=rng.randrange(3600))).isoformat(),
        "service": service, "level": level or ("ERROR" if rng.random() < .03 else "INFO"),
        "response_time_ms": latency or int(rng.lognormvariate(4.5, .4)),
    }


def detect(logs, minutes=60):
    buckets = buckets_from_logs(logs, minutes)
    return group_incidents(AnomalyDetector(minutes).fit(buckets).score(buckets), minutes)


def many(hour, n, **options):
    rng = random.Random(2)
    return [log(START + timedelta(hours=hour), rng, "payment-service", **options) for _ in range(n)]


@pytest.mark.parametrize("kind, options", [
    ("surge", {"extra": many(250, 80)}),
    ("errors", {"extra": many(250, 12, level="CRITICAL")}),
    ("latency", {"extra": many(250, 15, latency=3000)}),
])
def test_finds_the_right_kind_of_anomaly(kind, options):
    found = [i for i in detect(traffic(**options)) if i.service == "payment-service"]
    hour = START + timedelta(hours=250)
    assert (kind, hour) in [(i.kind, i.start) for i in found]


def test_silence_is_one_incident():
    drops = [i for i in detect(traffic(skip=range(250, 260))) if i.service == ALL]
    assert [(i.kind, i.start, i.end) for i in drops if i.kind == "drop"] == [
        ("drop", START + timedelta(hours=250), START + timedelta(hours=260))
    ]


def test_regular_traffic_is_quiet():
    assert len(detect(traffic())) <= 3


def test_current_bucket_is_not_a_silence():
    buckets = buckets_from_logs(traffic(), 60)
    detector = AnomalyDetector().fit(buckets)
    last = next(b for b in buckets if b.service == ALL and b.start.hour == 12)
    last.count, last.errors, last.latency = 0, 0, None
    assert detector.score([last])[0].kind == "drop"
    assert detector.score([last], incomplete_from=last.start)[0].kind is None


def test_needs_three_days_and_a_valid_bucket_size():
    with pytest.raises(NotEnoughData):
        detect(traffic(days=2))
    with pytest.raises(ValueError):
        AnomalyDetector(minutes=7)
