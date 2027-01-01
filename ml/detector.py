"""Detection d'anomalies sur les logs avec Isolation Forest (scikit-learn).

Les logs sont regroupes par service et par tranche de temps. Chaque tranche est comparee
au rythme habituel du service a la meme heure, puis l'ecart est note par le modele.
"""
import math
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

import numpy as np
from sklearn.ensemble import IsolationForest

ALL = "all-services"  # serie globale, en plus d'une serie par service
ERROR_LEVELS = ("ERROR", "CRITICAL")
KINDS = ("surge", "drop", "errors", "latency")
BUCKET_MINUTES = (5, 15, 60)
MIN_ACTIVE_DAYS = 3
MIN_GAP = 3.5  # ecart minimal, en ecarts types, pour garder ce que la foret signale


class NotEnoughData(Exception):
    """Historique trop court pour apprendre un rythme habituel."""


@dataclass
class Bucket:
    service: str
    start: datetime
    count: int = 0
    errors: int = 0
    latency: float | None = None  # mediane du temps de reponse, en ms


@dataclass
class Result:
    bucket: Bucket
    features: np.ndarray
    expected_count: float
    expected_errors: float
    expected_latency: float
    score: float = 0.0
    kind: str | None = None

    @property
    def is_anomaly(self):
        return self.kind is not None


@dataclass
class Incident:
    """Tranches anormales consecutives d'un meme service et d'un meme type."""
    service: str
    kind: str
    start: datetime
    end: datetime
    peak: Result
    results: list = field(default_factory=list)


def floor_time(value, minutes):
    seconds = int(value.timestamp())
    return datetime.fromtimestamp(seconds - seconds % (minutes * 60), timezone.utc)


def fill_gaps(buckets, minutes, end=None):
    """Ajoute les tranches vides : une absence de logs est aussi une information."""
    if not buckets:
        return []
    known = {(b.service, b.start): b for b in buckets}
    start = min(b.start for b in buckets)
    end = end or max(b.start for b in buckets)
    steps = int((end - start).total_seconds() // (minutes * 60)) + 1
    times = [start + timedelta(minutes=minutes * i) for i in range(steps)]
    return [
        known.get((service, time)) or Bucket(service, time)
        for service in sorted({b.service for b in buckets}) for time in times
    ]


def buckets_from_logs(logs, minutes):
    """Memes tranches que celles lues dans Elasticsearch, a partir de logs en memoire."""
    groups = defaultdict(list)
    for log in logs:
        time = datetime.fromisoformat(log["timestamp"].replace("Z", "+00:00"))
        for service in (log["service"], ALL):
            groups[service, floor_time(time, minutes)].append(log)
    buckets = []
    for (service, start), items in groups.items():
        times = [x["response_time_ms"] for x in items if x.get("response_time_ms")]
        buckets.append(Bucket(
            service, start, len(items),
            sum(x.get("level") in ERROR_LEVELS for x in items),
            float(np.median(times)) if times else None,
        ))
    return fill_gaps(buckets, minutes)


class AnomalyDetector:
    def __init__(self, minutes=60, contamination=0.03, random_state=42, min_gap=MIN_GAP):
        if minutes not in BUCKET_MINUTES:
            raise ValueError(f"Bucket size must be one of {BUCKET_MINUTES}")
        self.minutes = minutes
        self.contamination = contamination
        self.min_gap = min_gap
        self.random_state = random_state

    def fit(self, buckets):
        """Apprend le rythme de chaque service, puis la forme des ecarts normaux."""
        days = defaultdict(int)
        for b in buckets:
            if b.service == ALL:
                days[b.start.date()] += b.count
        active = [n for n in days.values() if n]
        if len(active) < MIN_ACTIVE_DAYS:
            raise NotEnoughData(
                f"{len(active)} active days, {MIN_ACTIVE_DAYS} required"
            )
        # Les jours presque vides (plateforme arretee) ne decrivent pas un rythme normal
        floor = 0.2 * float(np.median(active))
        self.active_days = {day for day, n in days.items() if n >= floor}
        training = [b for b in buckets if b.start.date() in self.active_days]

        self.hourly, self.error_rate, self.log_latency = {}, {}, {}
        for service in sorted({b.service for b in training}):
            own = [b for b in training if b.service == service]
            self._fit_service(service, own)
        self.max_expected = {
            s: max(v.values()) for s, v in self.hourly.items()
        }

        features = np.array([self._compare(b).features for b in training])
        self.model = IsolationForest(
            n_estimators=200, max_samples=min(1024, len(features)),
            random_state=self.random_state,
        ).fit(features)
        raw = -self.model.score_samples(features)
        self.base = float(np.median(raw))
        self.threshold = float(np.quantile(raw, 1 - self.contamination))
        self.trained_buckets = len(features)
        return self

    def _fit_service(self, service, own):
        by_hour = defaultdict(list)
        for b in own:
            by_hour[b.start.hour].append(b.count)
        # Les 10 % de valeurs les plus hautes sont ramenees au 90e centile, pour qu'un pic
        # passe ne devienne pas la norme
        mean = {
            h: float(np.minimum(v, np.quantile(v, 0.9)).mean()) for h, v in by_hour.items()
        }
        # Lissage avec les heures voisines
        self.hourly[service] = {
            h: (mean.get((h - 1) % 24, m) + 2 * m + mean.get((h + 1) % 24, m)) / 4
            for h, m in mean.items()
        }
        rates = sum(b.errors for b in own), sum(b.count for b in own)
        self.error_rate[service] = min(0.5, (rates[0] + 1) / (rates[1] + 20))

        values = [(math.log(b.latency), b.count) for b in own if b.latency]
        centre = float(np.median([v for v, _ in values])) if values else 0.0
        spread = [abs(v - centre) * math.sqrt(n) for v, n in values]
        self.log_latency[service] = (
            centre, max(0.15, 1.4826 * float(np.median(spread)) if spread else 0.5)
        )

    def _compare(self, b):
        """Ecarts entre une tranche et le rythme habituel, en nombre d'ecarts types."""
        expected = self.hourly[b.service].get(
            b.start.hour, float(np.mean(list(self.hourly[b.service].values())))
        )
        rate = self.error_rate[b.service]
        centre, spread = self.log_latency[b.service]
        volume = (b.count - expected) / math.sqrt(expected + 1)
        errors = (
            (b.errors - b.count * rate) / math.sqrt(b.count * rate * (1 - rate) + 0.5)
            if b.errors >= 2 else 0.0
        )
        latency = (
            (math.log(b.latency) - centre) * math.sqrt(b.count) / spread
            if b.latency and b.count >= 3 else 0.0
        )
        features = np.array([
            max(0.0, volume), max(0.0, -volume), max(0.0, errors), max(0.0, latency)
        ])
        return Result(b, features, expected, b.count * rate, math.exp(centre))

    def score(self, buckets, incomplete_from=None):
        """Note chaque tranche de 0 a 100 ; 50 et plus = anomalie.

        incomplete_from : debut de la tranche en cours, ou un manque de logs est normal.
        """
        results = [self._compare(b) for b in buckets if b.service in self.hourly]
        if not results:
            return []
        for r in results:
            if incomplete_from and r.bucket.start >= incomplete_from:
                r.features[1] = 0.0
        raw = -self.model.score_samples(np.array([r.features for r in results]))
        for r, value in zip(results, raw):
            gap = float(r.features.max())
            r.score = self._scale(value, gap)
            if gap < self.min_gap:
                r.score = min(r.score, 49.9)
            elif r.score >= 50:
                r.kind = KINDS[int(np.argmax(r.features))]
        return results

    def _scale(self, value, gap):
        position = (value - self.base) / max(1e-9, self.threshold - self.base)
        if position < 1:
            return round(50 * max(0.0, position) * 0.998, 1)
        # Au-dela du seuil, la foret sature : l'ecart le plus fort departage les anomalies
        return round(100 - 50 * math.exp(-gap / 12), 1)


def group_incidents(results, minutes):
    """Reunit les tranches anormales qui se suivent ; un silence dure jusqu'au log suivant."""
    incidents, step = [], timedelta(minutes=minutes)
    by_service = defaultdict(list)
    for r in results:
        by_service[r.bucket.service].append(r)
    for service, items in by_service.items():
        current = None
        for r in sorted(items, key=lambda x: x.bucket.start):
            same = current and current.end == r.bucket.start
            if r.is_anomaly and same and current.kind == r.kind:
                current.results.append(r)
                current.end += step
                if r.score > current.peak.score:
                    current.peak = r
            elif r.is_anomaly:
                current = Incident(service, r.kind, r.bucket.start, r.bucket.start + step, r, [r])
                incidents.append(current)
            elif same and current.kind == "drop" and r.bucket.count == 0:
                current.end += step
    return sorted(incidents, key=lambda i: i.start)
