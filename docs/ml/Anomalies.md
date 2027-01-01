# Détection d'anomalies (service `ml-worker`)

## Fonctionnement
Toutes les 2 minutes, `ml-worker` lit 30 jours de logs dans Elasticsearch et les regroupe par service et par tranche de temps (5, 15 ou 60 minutes, variable `ML_BUCKET_MINUTES`, 60 par défaut).

1. **Rythme habituel** : volume moyen du service à cette heure, taux d'erreur et temps de réponse médian.
2. **Écarts** : pic de trafic (`surge`), silence (`drop`), erreurs (`errors`) et lenteur (`latency`), en nombre d'écarts types.
3. **Isolation Forest** (scikit-learn, 200 arbres) : isole les combinaisons d'écarts rares. Une anomalie doit aussi dépasser 3,5 écarts types.
4. **Résultat** : score de 50 à 100, description et valeurs dominantes (message, événement, IP, utilisateur), enregistrés dans la collection MongoDB `anomalies`.

API : `GET /api/anomalies`, `GET /api/anomalies/{id}`, `GET /api/anomalies/status`.

## Évaluation
Apprentissage sur les 20 premiers jours de `data/ecommerce_logs.json`, test sur les 10 derniers. 160 anomalies artificielles (20 essais de 8), placées à des moments connus.

| Tranche | Méthode | Précision | Rappel | F1 | Fausses alertes / jour |
|---|---|---|---|---|---|
| 60 min | Seuil fixe, 3 écarts types | 58% | 100% | 0.74 | 0.6 |
| 60 min | Seuil fixe, 3,5 écarts types | 73% | 99% | 0.84 | 0.3 |
| 60 min | Isolation Forest seule | 12% | 100% | 0.21 | 5.9 |
| 60 min | Isolation Forest + écart minimal (retenu) | 73% | 99% | 0.84 | 0.3 |
| 15 min | Seuil fixe, 3 écarts types | 25% | 68% | 0.37 | 1.6 |
| 15 min | Seuil fixe, 3,5 écarts types | 38% | 64% | 0.47 | 0.8 |
| 15 min | Isolation Forest seule | 4% | 100% | 0.08 | 17.6 |
| 15 min | Isolation Forest + écart minimal (retenu) | 37% | 62% | 0.46 | 0.8 |
| 5 min | Seuil fixe, 3 écarts types | 17% | 52% | 0.26 | 2.0 |
| 5 min | Seuil fixe, 3,5 écarts types | 26% | 41% | 0.32 | 1.0 |
| 5 min | Isolation Forest seule | 3% | 99% | 0.06 | 23.3 |
| 5 min | Isolation Forest + écart minimal (retenu) | 25% | 40% | 0.31 | 1.0 |

| Tranche | Pic de trafic | Silence | Erreurs | Lenteur |
|---|---|---|---|---|
| 60 min | 100% | 100% | 98% | 98% |
| 15 min | 88% | 0% | 72% | 88% |
| 5 min | 72% | 0% | 20% | 68% |

## Ce que montrent les résultats
- La tranche de 60 minutes est la meilleure : avec environ 330 logs par jour, les tranches plus courtes contiennent trop peu de logs.
- Isolation Forest seule signale trop de tranches. L'écart minimal supprime presque toutes ces fausses alertes.
- Sur ces données, un seuil fixe de 3,5 écarts types fait aussi bien. L'essentiel du gain vient du rythme habituel appris par service et par heure.

Limites : logs simulés et anomalies artificielles. Les réglages ont été choisis sur 5 autres essais, mais sur les mêmes 10 jours de logs.

Reproduire : `docker compose run --rm ml-worker python evaluation.py`
