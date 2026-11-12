# Architecture détaillée (SCRUM-14)

Ce document décrit comment les données sont organisées dans Elasticsearch, MongoDB et Redis. Les champs des logs correspondent à ceux générés par `scripts/generate_logs.py`.

## 1. Elasticsearch : index `logs-ecommerce`

Réglages : 1 shard, 0 réplica (cluster mono-nœud).

| Champ | Type | Rôle |
|---|---|---|
| `timestamp` | date | filtre par date, histogramme |
| `level` | keyword | filtre par niveau (DEBUG, INFO, WARN, ERROR) |
| `service` | keyword | filtre par service |
| `event` | keyword | type d'action (login, payment_processed, ...) |
| `message` | text + sous-champ keyword | recherche en texte libre |
| `method` | keyword | méthode HTTP |
| `endpoint` | keyword | route appelée |
| `status_code` | short | code HTTP |
| `response_time_ms` | integer | temps de réponse |
| `request_id` | keyword | identifiant de requête |
| `user_id` | keyword | utilisateur |
| `session_id` | keyword | session |
| `ip_address` | ip | adresse IP |
| `user_agent` | text + sous-champ keyword | navigateur |
| `product_id` | integer | produit concerné |
| `order_id` | keyword | commande |
| `amount` | float | montant |
| `currency` | keyword | devise (TND, EUR) |
| `payment_method` | keyword | moyen de paiement |
| `file_id` | keyword | lien vers la collection MongoDB `files` (ajouté par Logstash) |
| `source_file` | keyword | nom du fichier d'origine (ajouté par Logstash) |
| `ingested_at` | date | date d'indexation (ajoutée par Logstash) |

La recherche en texte libre porte sur `message`, `endpoint` et `event`. Les filtres (niveau, service, date) utilisent les champs `keyword` et `date`.

## 2. MongoDB : base `logs_platform`

Deux collections : `files` (fichiers uploadés) et `search_history` (historique des recherches).

```mermaid
erDiagram
    FILES {
        ObjectId _id PK
        string filename
        string format "csv ou json"
        int size_bytes
        int rows_total
        int rows_indexed
        int rows_failed
        string status "uploaded, ingesting, done, failed"
        date uploaded_at
        date ingested_at
        string error_message
    }
    SEARCH_HISTORY {
        ObjectId _id PK
        string query
        object filters "level, service, date_from, date_to"
        int page
        int results_count
        int duration_ms
        bool from_cache
        date searched_at
    }
    FILES ||--o{ LOGS_ECOMMERCE : "file_id"
```

Index MongoDB : `files.uploaded_at` (décroissant) et `search_history.searched_at` (décroissant).

## 3. Redis : cache des recherches

| Clé | Contenu | Durée de vie |
|---|---|---|
| `search:<hash>` | résultats Elasticsearch d'une recherche (requête + filtres + page) | 5 minutes |
| `stats:home` | compteurs de la page d'accueil | 1 minute |

`<hash>` est le SHA-256 des paramètres de recherche normalisés. À la fin d'une ingestion, les clés `search:*` et `stats:*` sont supprimées pour éviter des résultats périmés.

```mermaid
flowchart LR
    U[Utilisateur] --> W[Webapp Flask]
    W -->|1. cherche la clé| R[(Redis)]
    R -->|hit : résultats| W
    W -->|2. miss : requête| E[(Elasticsearch)]
    E -->|résultats| W
    W -->|3. stocke avec TTL| R
    W -->|4. enregistre la recherche| M[(MongoDB search_history)]
```
