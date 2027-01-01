"""Prediction du nombre d'erreurs par regression de Poisson (scikit-learn).

Un nombre d'erreurs est un petit entier positif : la regression de Poisson y est adaptee.
Le modele suit l'heure de la journee et la tendance des derniers jours.
"""
import math
from collections import defaultdict
from datetime import timedelta

import numpy as np
from scipy.stats import nbinom, poisson
from sklearn.linear_model import PoissonRegressor

from detector import MIN_ACTIVE_DAYS, NotEnoughData

HORIZON_DAYS = 7
CONFIDENCE = 0.9


def describe(times, origin):
    """Heure (deux periodes par jour) et rang du jour, pour la regression."""
    hours = np.array([t.hour for t in times]) * 2 * math.pi / 24
    days = np.array([(t - origin).total_seconds() / 86400 for t in times]) / 30
    return np.column_stack([
        np.sin(hours), np.cos(hours), np.sin(2 * hours), np.cos(2 * hours), days
    ])


class ErrorForecaster:
    def fit(self, hours):
        """hours : {debut de l'heure: nombre d'erreurs}, sans les heures anormales."""
        days = defaultdict(int)
        for time in hours:
            days[time.date()] += 1
        if len(days) < MIN_ACTIVE_DAYS:
            raise NotEnoughData(f"{len(days)} usable days, {MIN_ACTIVE_DAYS} required")
        times = sorted(hours)
        self.origin = times[0]
        values = np.array([hours[t] for t in times], dtype=float)
        self.usual_per_day = float(values.mean() * 24)
        self.model = None
        if values.sum() > 0:
            x = describe(times, self.origin)
            self.model = PoissonRegressor(alpha=0.05, max_iter=500).fit(x, values)
            mean = self.model.predict(x)
            # Dispersion reelle : au-dessus de 1, l'intervalle doit etre plus large que Poisson
            self.dispersion = max(1.0, float(((values - mean) ** 2 / mean).mean()))
        return self

    def predict(self, times):
        if self.model is None:
            return np.zeros(len(times))
        return self.model.predict(describe(times, self.origin))

    def interval(self, mean):
        """Intervalle de confiance a 90 % autour d'un nombre d'erreurs attendu."""
        if mean <= 0:
            return 0, 0
        low, high = (1 - CONFIDENCE) / 2, (1 + CONFIDENCE) / 2
        if self.dispersion <= 1.001:
            law = poisson(mean)
        else:
            law = nbinom(mean / (self.dispersion - 1), 1 / self.dispersion)
        return int(law.ppf(low)), int(law.ppf(high))

    def point(self, time, mean):
        low, high = self.interval(mean)
        return {"time": time, "expected": round(float(mean), 2), "low": low, "high": high}

    def next_hours(self, start, count=24):
        times = [start + timedelta(hours=i) for i in range(count)]
        return [self.point(t, m) for t, m in zip(times, self.predict(times))]

    def next_days(self, start, count=HORIZON_DAYS):
        """Total de chaque jour complet a partir de start (minuit UTC)."""
        result = []
        for i in range(count):
            day = start + timedelta(days=i)
            total = self.predict([day + timedelta(hours=h) for h in range(24)]).sum()
            result.append(self.point(day, total))
        return result

    def trend(self, days):
        """Evolution prevue par rapport a la moyenne habituelle, en %."""
        if not self.usual_per_day:
            return "stable", 0
        change = np.mean([d["expected"] for d in days]) / self.usual_per_day - 1
        name = "rising" if change > 0.25 else "falling" if change < -0.25 else "stable"
        return name, round(100 * float(change))
