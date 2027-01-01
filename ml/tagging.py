"""Categorie automatique des logs (classification) et extraction des IP, emails, URL et comptes."""
import math
import re

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline, make_union

# Le service d'un log donne sa categorie : ces logs servent d'exemples d'apprentissage
CATEGORIES = {
    "auth-service": "account", "catalog-service": "catalog", "cart-service": "cart",
    "order-service": "order", "payment-service": "payment", "inventory-service": "stock",
    "shipping-service": "shipping",
}
OTHER = "other"
MIN_CONFIDENCE = 0.35
SLOW_MS = 1000
LIMIT = 20

BYTE = r"(?:25[0-5]|2[0-4]\d|1?\d?\d)"
ENTITIES = {
    "ip": re.compile(rf"(?<![\w.])(?:{BYTE}\.){{3}}{BYTE}(?![\w.]*\d)"),
    "email": re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    "url": re.compile(r"https?://[^\s\"'<>]+[^\s\"'<>.,;:)]"),
    "username": re.compile(
        r"(?:\buser(?:name)?\s*[=:]\s*[\"']?|\blogin\s*[=:]\s*[\"']?)([\w.-]+)|\b(user_\d+)\b", re.I
    ),
}


def extract_entities(message):
    """{"ip": [...], "email": [...]} avec seulement ce qui est present dans le message."""
    found = {}
    for name, pattern in ENTITIES.items():
        values = [
            next(filter(None, m.groups()), None) if m.groups() else m.group()
            for m in pattern.finditer(message or "")
        ]
        if values:
            found[name] = list(dict.fromkeys(values))[:LIMIT]
    return found


def extra_tags(log):
    """Etiquettes simples, deduites des champs du log."""
    message = str(log.get("message") or "").lower()
    status, duration = log.get("status_code"), log.get("response_time_ms")
    tests = {
        "error": log.get("level") in ("ERROR", "CRITICAL"),
        "slow": isinstance(duration, (int, float)) and duration > SLOW_MS,
        "timeout": "timeout" in message or "timed out" in message or status == 504,
        "security": status in (401, 403) or "invalid credentials" in message,
    }
    return [name for name, present in tests.items() if present]


class CategoryClassifier:
    """Regression logistique sur les mots et morceaux de mots des messages."""

    def fit(self, patterns):
        """patterns : liste de (message, service, nombre)."""
        known = [(m, CATEGORIES[s], n) for m, s, n in patterns if s in CATEGORIES]
        labels = [label for _, label, _ in known]
        self.model = None
        if len(set(labels)) < 2:
            return self
        self.model = make_pipeline(
            make_union(
                TfidfVectorizer(sublinear_tf=True),
                TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), sublinear_tf=True),
            ),
            LogisticRegression(alpha=0.1, class_weight="balanced", max_iter=1000),
        )
        weights = [1 + math.log(n) for _, _, n in known]
        self.model.fit(
            [m for m, _, _ in known], labels, logisticregression__sample_weight=weights
        )
        return self

    def predict(self, messages):
        """Liste de (categorie, confiance) ; "other" si le modele hesite."""
        if self.model is None or not messages:
            return [(OTHER, 0.0)] * len(messages)
        features = self.model[:-1].transform(messages)
        chances = self.model[-1].predict_proba(features)
        chances[features.getnnz(axis=1) == 0] = 0  # aucun mot connu : le modele ne sait pas
        best = chances.argmax(axis=1)
        names = self.model.classes_[best]
        values = chances[np.arange(len(best)), best]
        return [
            (str(name), round(float(p), 2)) if p >= MIN_CONFIDENCE else (OTHER, round(float(p), 2))
            for name, p in zip(names, values)
        ]


def tag_logs(logs, classifier):
    """Champs a ajouter a chaque log : category, category_confidence, ml_tags et entities."""
    unknown = [log for log in logs if log.get("service") not in CATEGORIES]
    texts = list(dict.fromkeys(str(log.get("message") or "") for log in unknown))
    predicted = dict(zip(texts, classifier.predict(texts)))
    result = []
    for log in logs:
        service = log.get("service")
        category, confidence = (
            (CATEGORIES[service], 1.0) if service in CATEGORIES
            else predicted[str(log.get("message") or "")]
        )
        fields = {
            "category": category, "category_confidence": confidence, "ml_tags": extra_tags(log),
        }
        entities = extract_entities(str(log.get("message") or ""))
        if entities:
            fields["entities"] = entities
        result.append(fields)
    return result
