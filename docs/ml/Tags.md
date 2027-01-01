# Catégories, entités et alertes (service `ml-worker`)

## 1. Catégorie automatique (`tagging.py`)
Chaque log reçoit une catégorie : account, catalog, cart, order, payment, stock ou shipping.
- **Service connu** : la catégorie vient du service. Ces logs sont aussi les exemples d'apprentissage.
- **Service inconnu** (fichier TXT uploadé, par exemple) : une **régression logistique** (scikit-learn, TF-IDF sur mots et morceaux de mots) la prédit à partir du message. Si elle hésite, la catégorie est `other`.

Le modèle est réappris à chaque passage avec les derniers logs.

| Test | Résultat |
|---|---|
| 13 messages du simulateur, jamais vus à l'apprentissage | 13 sur 13 |
| Chaque message retiré à son tour de l'apprentissage (32) | 18 justes, 6 `other`, 8 faux |

Le second test est volontairement difficile : par exemple, sans « Order created », peu d'exemples parlent encore de commande. Le modèle est fiable quand le vocabulaire est connu, et limité sinon.

Étiquettes simples en plus : `error`, `slow` (plus de 1 s), `timeout`, `security` (401, 403 ou identifiants invalides).

## 2. Extraction d'entités
Les IP, emails, URL et noms d'utilisateur présents dans les messages sont extraits par expressions régulières.

Champs ajoutés dans Elasticsearch : `category`, `category_confidence`, `ml_tags`, `entities.ip`, `entities.email`, `entities.url`, `entities.username`. Les champs existants ne changent pas.

Fichier d'essai : `docs/ml/exemple_upload.txt`.

## 3. Alertes
- Une anomalie des 3 derniers jours dont le score atteint le seuil (80 par défaut, réglable dans la page Machine Learning) crée une alerte dans Alert Center.
- Si les erreurs prévues dépassent de plus de 25 % la moyenne habituelle, une alerte préventive « Rising Error Trend » est créée.
