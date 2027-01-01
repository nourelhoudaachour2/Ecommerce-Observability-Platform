# Groupes de messages et prédiction des erreurs (service `ml-worker`)

## 1. Groupes de messages (`patterns.py`)
1. **Modèles de messages** : les parties variables (nombres, IP, emails, URL, identifiants) sont remplacées. « Order 12 created » et « Order 15 created » deviennent « Order <number> created ».
2. **TF-IDF** : chaque modèle devient un vecteur de mots.
3. **Clustering hiérarchique** (scikit-learn, distance cosinus) : les messages proches forment un groupe. Le seuil retenu est celui qui donne la meilleure silhouette.
4. **Nouveaux messages** : un message vu pour la première fois depuis moins de 7 jours est « nouveau ». Son score va de 0 (proche d'un message connu) à 1 (jamais vu).

Limite : le regroupement se fait sur les mots, pas sur le sens. « Order completed » peut rejoindre « Search completed ».

## 2. Prédiction des erreurs (`forecast.py`)
**Régression de Poisson**, adaptée aux petits nombres entiers. Elle utilise l'heure de la journée et la tendance des 30 derniers jours, et donne les 24 prochaines heures et les 7 prochains jours, avec un intervalle à 90 %. Les incidents déjà détectés sont exclus de l'apprentissage.

Test sur `data/ecommerce_logs.json` : prédiction du lendemain, 15 jours de suite.

| Méthode | Erreur moyenne (erreurs par jour) |
|---|---|
| Comme la veille | 2,5 |
| Moyenne des 7 derniers jours | 1,6 |
| Régression de Poisson | 1,6 |

Les 15 valeurs réelles étaient dans l'intervalle. Les erreurs simulées sont réparties au hasard, sans tendance : la régression ne peut donc pas faire mieux que la moyenne. Elle apporte en plus le détail par heure, l'intervalle et la tendance.

API : `GET /api/log-patterns`, `GET /api/forecast`.
