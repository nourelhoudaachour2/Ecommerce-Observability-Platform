"""Regroupement des messages de logs (NLP) et detection des nouveaux types de messages."""
import re
from dataclasses import dataclass, field
from datetime import timedelta

import numpy as np
from sklearn.cluster import AgglomerativeClustering
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import silhouette_score

# Parties variables d'un message, de la plus precise a la plus generale
VARIABLES = [
    (re.compile(r"https?://\S+"), "<url>"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "<email>"),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"), "<ip>"),
    (re.compile(r"\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b", re.I), "<id>"),
    (re.compile(r"\b[a-z]+[-_](?=\w*\d)\w+\b", re.I), "<id>"),
    (re.compile(r"\b\d+(?:[.,]\d+)?\b"), "<number>"),
]
THRESHOLDS = (0.6, 0.7, 0.8, 0.9)
NEW_DAYS = 7  # un message est nouveau pendant 7 jours
MIN_HISTORY_DAYS = 3


@dataclass
class Pattern:
    template: str
    count: int = 0
    errors: int = 0
    services: set = field(default_factory=set)
    first_seen: object = None
    last_seen: object = None
    example: str = ""
    group: int = 0
    group_name: str = ""
    novelty: float = 0.0  # 0 : deja connu, 1 : sans ressemblance avec les messages connus
    is_new: bool = False


def to_template(message):
    for pattern, label in VARIABLES:
        message = pattern.sub(label, message)
    return " ".join(message.split())


def merge_messages(rows):
    """Une ligne par message -> un Pattern par modele de message."""
    patterns = {}
    for row in rows:
        template = to_template(row["message"])
        p = patterns.setdefault(template, Pattern(template, example=row["message"]))
        p.count += row["count"]
        p.errors += row["errors"]
        p.services |= set(row["services"])
        p.first_seen = min(filter(None, (p.first_seen, row["first_seen"])))
        p.last_seen = max(filter(None, (p.last_seen, row["last_seen"])))
    return sorted(patterns.values(), key=lambda p: (-p.count, p.template))


def vectors(templates):
    texts = [re.sub(r"[<>]", "", t) for t in templates]
    return TfidfVectorizer(
        stop_words="english", sublinear_tf=True, token_pattern=r"(?u)\b\w+\b"
    ).fit_transform(texts).toarray()


def cluster(patterns):
    """Groupe les modeles proches ; le seuil retenu est celui de la meilleure silhouette."""
    if len(patterns) < 4:
        for i, p in enumerate(patterns):
            p.group, p.group_name = i, p.template
        return None
    matrix = vectors([p.template for p in patterns])
    # Un message sans mot utile a un vecteur nul, que la distance cosinus refuse
    matrix = np.hstack([matrix, np.where(matrix.any(axis=1), 0, 1)[:, None]])
    best = None
    for threshold in THRESHOLDS:
        labels = AgglomerativeClustering(
            n_clusters=None, distance_threshold=threshold, metric="cosine", linkage="average"
        ).fit_predict(matrix)
        if 1 < len(set(labels)) < len(patterns):
            quality = silhouette_score(matrix, labels, metric="cosine")
            if best is None or quality > best[0]:
                best = quality, labels
    quality, labels = best or (None, range(len(patterns)))
    names = {}
    for p, label in zip(patterns, labels):  # tries par nombre : le premier donne son nom
        names.setdefault(label, (len(names), p.template))
        p.group, p.group_name = names[label]
    return quality


def find_new(patterns, now):
    """Marque les messages apparus recemment, et mesure leur distance aux messages connus."""
    if not patterns:
        return
    recent = now - timedelta(days=NEW_DAYS)
    if min(p.first_seen for p in patterns) > now - timedelta(days=MIN_HISTORY_DAYS):
        return  # sans historique, tout paraitrait nouveau
    matrix = vectors([p.template for p in patterns])
    known = [i for i, p in enumerate(patterns) if p.first_seen < recent]
    for i, p in enumerate(patterns):
        if p.first_seen >= recent:
            p.is_new = True
            similarity = max((float(matrix[i] @ matrix[k]) for k in known), default=0.0)
            p.novelty = round(1 - min(1.0, similarity), 2)


def analyse(rows, now):
    patterns = merge_messages(rows)
    quality = cluster(patterns) if patterns else None
    find_new(patterns, now)
    return patterns, quality
