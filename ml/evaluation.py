"""Mesure la qualite de la detection avec des anomalies placees a des moments connus.

Le modele apprend sur les 20 premiers jours ; les anomalies sont ajoutees dans les 10
derniers, qu'il n'a jamais vus. Usage : python evaluation.py [logs.json]
"""
import copy
import json
import random
import sys
from datetime import datetime, timedelta

from detector import ALL, BUCKET_MINUTES, AnomalyDetector, buckets_from_logs, floor_time

TRAIN_DAYS = 20
RUNS = range(100, 120)
KINDS = ("surge", "drop", "errors", "latency")


def moment(log):
    return datetime.fromisoformat(log["timestamp"].replace("Z", "+00:00"))


def inject(logs, start, seed):
    """Ajoute 2 anomalies de chaque type, chacune un jour different, entre 9 h et 20 h."""
    rng, logs, truth = random.Random(seed), copy.deepcopy(logs), []
    days = rng.sample(range(10), 8)
    services = sorted({x["service"] for x in logs})
    weights = [sum(x["service"] == s for x in logs) for s in services]
    for i, day in enumerate(days):
        kind = KINDS[i % 4]
        begin = start + timedelta(days=day, hours=rng.randrange(9, 20))
        end = begin + timedelta(hours=1)
        service = ALL if kind == "drop" else rng.choices(services, weights)[0]
        window = [x for x in logs if begin <= moment(x) < end]
        if kind == "drop":  # plus aucun log pendant une heure
            logs = [x for x in logs if not begin <= moment(x) < end]
        else:
            own = [x for x in window if x["service"] == service]
            model = own or [x for x in logs if x["service"] == service][:20]
            if kind == "surge":  # au moins 15 logs de plus, ou 3 fois le trafic
                for _ in range(max(15, 2 * len(own))):
                    log = dict(rng.choice(model))
                    log["timestamp"] = (
                        begin + timedelta(seconds=rng.randrange(3600))
                    ).isoformat()
                    logs.append(log)
            else:  # incident : 8 requetes touchees au minimum
                while len(own) < 8:
                    log = dict(rng.choice(model))
                    log["timestamp"] = (
                        begin + timedelta(seconds=rng.randrange(3600))
                    ).isoformat()
                    logs.append(log)
                    own.append(log)
                for log in own:
                    if kind == "latency":
                        log["response_time_ms"] *= 4
                    elif rng.random() < 0.6:
                        log["level"] = "ERROR"
        truth.append((service, kind, begin, end))
    return logs, truth


def simple_rule(gap):
    """Reference sans foret : une alerte des que l'ecart depasse un seuil fixe."""
    def method(detector, buckets):
        results = detector.score(buckets)
        for r in results:
            r.kind = "rule" if r.features.max() >= gap else None
        return results
    return method


def count(results, truth):
    """Anomalies retrouvees, alertes justes et fausses alertes (par heure et par service)."""
    alerts = {(r.bucket.service, floor_time(r.bucket.start, 60)) for r in results if r.is_anomaly}
    related = {b for _, _, b, _ in truth}
    found = {
        (kind, begin) for service, kind, begin, _ in truth
        if any(time == begin and name in (service, ALL) or kind == "drop" and time == begin
               for name, time in alerts)
    }
    false = [a for a in alerts if a[1] not in related]
    return found, len(alerts) - len(false), len(false)


def measure(logs, minutes, method, runs=RUNS, **options):
    first = floor_time(min(map(moment, logs)), 60).replace(hour=0)
    split = first + timedelta(days=TRAIN_DAYS)
    train = [x for x in logs if moment(x) < split]
    test = [x for x in logs if moment(x) >= split]
    detector = AnomalyDetector(minutes, **options).fit(buckets_from_logs(train, minutes))
    total = dict.fromkeys(KINDS, 0)
    hits, false, planted = dict(total), 0, dict(total)
    for seed in runs:
        changed, truth = inject(test, split, seed)
        buckets = buckets_from_logs(changed, minutes)
        found, _, wrong = count(method(detector, buckets), truth)
        false += wrong
        for _, kind, _, _ in truth:
            planted[kind] += 1
        for kind, _ in found:
            hits[kind] += 1
    tp, all_planted = sum(hits.values()), sum(planted.values())
    precision, recall = tp / max(1, tp + false), tp / all_planted
    return {
        "precision": precision, "recall": recall,
        "f1": 2 * precision * recall / max(1e-9, precision + recall),
        "false_per_day": false / len(runs) / 10,
        "by_kind": {k: hits[k] / planted[k] for k in KINDS},
    }


def detect(detector, buckets):
    return detector.score(buckets)


METHODS = (
    ("Seuil fixe, 3 écarts types", simple_rule(3), {}),
    ("Seuil fixe, 3,5 écarts types", simple_rule(3.5), {}),
    ("Isolation Forest seule", detect, {"min_gap": 0}),
    ("Isolation Forest + écart minimal (retenu)", detect, {}),
)


def report(logs):
    lines = ["| Tranche | Méthode | Précision | Rappel | F1 | Fausses alertes / jour |",
             "|---|---|---|---|---|---|"]
    kinds = ["| Tranche | Pic de trafic | Silence | Erreurs | Lenteur |", "|---|---|---|---|---|"]
    for minutes in reversed(BUCKET_MINUTES):
        for name, method, options in METHODS:
            m = measure(logs, minutes, method, **options)
            lines.append(
                f"| {minutes} min | {name} | {m['precision']:.0%} | {m['recall']:.0%} "
                f"| {m['f1']:.2f} | {m['false_per_day']:.1f} |"
            )
        kinds.append(f"| {minutes} min | " + " | ".join(
            f"{m['by_kind'][k]:.0%}" for k in KINDS) + " |")
    return "\n".join(lines), "\n".join(kinds)


if __name__ == "__main__":
    path = sys.argv[1] if len(sys.argv) > 1 else "/data/ecommerce_logs.json"
    with open(path, encoding="utf-8") as source:
        entries = [json.loads(line) for line in source]
    for table in report(entries):
        print(table, end="\n\n")
