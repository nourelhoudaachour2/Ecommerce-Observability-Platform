# Modèles de données MongoDB

Base : `logs_platform`. Les logs restent dans Elasticsearch ; MongoDB garde ce qui change ou appartient à un utilisateur. Toutes les dates sont en UTC.

| Collection | Contenu | Écrite par |
|---|---|---|
| `users` | comptes et rôles | webapp |
| `uploads` | fichiers importés et avancement | webapp |
| `search_history` | recherches effectuées | webapp |
| `dashboards` | dashboard personnalisé de chaque utilisateur | webapp |
| `alerts` | règles d'alerte | webapp |
| `alert_events` | alertes déclenchées | alert-worker, ml-worker, webapp |
| `notification_state` | date de mise en service des notifications | alert-worker |
| `anomalies` | anomalies détectées | ml-worker |
| `log_patterns` | groupes de messages similaires | ml-worker |
| `forecasts` | prédiction des erreurs (un seul document) | ml-worker |
| `ml_status` | dernier passage de chaque modèle | ml-worker |
| `ml_settings` | score minimal d'une alerte ML | webapp |

## Relations
MongoDB n'impose pas de clé étrangère : ces liens sont gérés par l'application.

```mermaid
erDiagram
    users ||--o| dashboards : "_id = _id"
    users ||--o{ search_history : "email = user"
    alerts ||--o{ alert_events : "_id = rule_id"
    anomalies ||--o| alert_events : "ml- + _id = fingerprint"
    uploads ||--o{ LOGS_ELASTICSEARCH : "file_id = upload_file_id"
```

## users
Index unique : `email`.
```json
{
  "_id": "ObjectId",
  "email": "analyste@example.com",
  "name": "Analyste",
  "role": "admin | analyst | viewer",
  "password_hash": "empreinte, jamais le mot de passe",
  "active": true,
  "must_change_password": false,
  "auth_version": 2,
  "created_at": "Date",
  "last_login": "Date ou null"
}
```
`auth_version` augmente à chaque changement de mot de passe, ce qui ferme les sessions déjà ouvertes.

## uploads
```json
{
  "file_id": "uuid, aussi utilisé comme nom du fichier stocké",
  "filename": "logs.csv",
  "format": "csv | json | txt | log",
  "size_bytes": 52480,
  "records_count": 300,
  "indexed_count": 300,
  "columns": ["timestamp", "level", "service", "message"],
  "uploaded_at": "Date",
  "progress_at": "Date du dernier avancement",
  "status": "processing | success | partial | failed",
  "index": "logs-ecommerce"
}
```

## search_history
```json
{
  "user": "analyste@example.com",
  "endpoint": "/logs",
  "query": "payment",
  "filters": { "level": "ERROR", "service": null, "status_code": null, "start_date": null, "end_date": null },
  "pagination": { "page": 1, "per_page": 12 },
  "sort": "desc",
  "result_count": 29,
  "timestamp": "Date"
}
```

## dashboards
`_id` est celui de l'utilisateur : un seul dashboard par compte. L'ordre de la liste est l'ordre d'affichage.
```json
{
  "_id": "ObjectId de l'utilisateur",
  "blocks": [
    { "id": "errors" },
    { "id": "top-errors", "service": "payment-service", "period": "24h" }
  ],
  "updated_at": "Date"
}
```

## alerts
Types de règle : `match` (nombre de logs), `error_rate`, `pattern` (texte, expression régulière) et `silence` (absence de logs). `cooldown_minutes` fixe le repos après une alerte.

`condition` change selon la règle : c'est l'intérêt d'une base sans schéma fixe.
```json
{
  "_id": "ObjectId",
  "name": "High Error Rate",
  "description": "Detect abnormal error rates",
  "condition": { "type": "error_rate", "threshold": 5, "window_minutes": 5, "severity": "high" },
  "enabled": true,
  "created_at": "Date",
  "updated_at": "Date"
}
```

## alert_events
Index : `fingerprint` unique, (`status`, `last_seen`), (`severity`, `service`).
```json
{
  "fingerprint": "empreinte qui évite les doublons",
  "rule_id": "identifiant de la règle, ou ml-anomaly / ml-forecast",
  "rule_name": "Payment Failure",
  "service": "payment-service",
  "severity": "critical | high | warning | info",
  "message": "Payment Failure detected in payment-service: 6 logs",
  "condition": { "service": "payment-service", "level": "ERROR" },
  "occurrences": 6,
  "observed_value": 6,
  "threshold": 1,
  "unit": "logs",
  "window_minutes": 5,
  "window_start": "Date",
  "first_seen": "Date",
  "last_seen": "Date",
  "sample_log_ids": ["identifiants Elasticsearch, 20 au maximum"],
  "source": "logs-ecommerce",
  "status": "active | acknowledged | resolved",
  "status_history": [{ "status": "resolved", "timestamp": "2026-12-30T10:00:00+00:00", "by": "Analyste" }],
  "comments": [{ "text": "Gateway restarted", "by": "Analyste", "timestamp": "2026-12-30T09:58:00+00:00" }],
  "snoozed_until": "Date ou null",
  "escalation_level": 2,
  "notified": true,
  "notified_at": "Date",
  "created_at": "Date",
  "updated_at": "Date"
}
```

## anomalies
`_id` est calculé à partir du service, du type, de la tranche et du début : relancer le modèle ne crée pas de doublon.
```json
{
  "_id": "24 caractères hexadécimaux",
  "service": "payment-service, ou all-services pour toute la plateforme",
  "kind": "surge | drop | errors | latency",
  "score": 99.4,
  "start": "Date",
  "end": "Date",
  "bucket_minutes": 60,
  "description": "Traffic surge on payment-service: 73 logs, about 1 expected",
  "influencers": [{ "field": "event", "value": "payment_processed", "count": 70, "share": 0.96 }],
  "observed": { "logs": 73, "errors": 18, "response_time_ms": 611 },
  "expected": { "logs": 0.6, "errors": 2.7, "response_time_ms": 180 },
  "detected_at": "Date",
  "updated_at": "Date"
}
```

## log_patterns
```json
{
  "_id": "24 caractères hexadécimaux",
  "template": "Order <number> created",
  "example": "Order 12 created",
  "count": 420,
  "errors": 0,
  "services": ["order-service"],
  "first_seen": "Date",
  "last_seen": "Date",
  "group": 4,
  "group_name": "Order created",
  "is_new": false,
  "novelty": 0.0,
  "updated_at": "Date"
}
```

## forecasts
```json
{
  "_id": "errors",
  "model": "Poisson regression",
  "confidence": 0.9,
  "usual_per_day": 9.9,
  "trend": "rising | stable | falling",
  "change_percent": -1,
  "history": [{ "time": "Date", "errors": 11, "abnormal": false }],
  "next_hours": [{ "time": "Date", "expected": 0.62, "low": 0, "high": 2 }],
  "next_days": [{ "time": "Date", "expected": 9.78, "low": 5, "high": 15 }],
  "updated_at": "Date"
}
```

## ml_status et ml_settings
```json
{ "_id": "anomalies", "status": "ready | waiting", "last_run": "Date", "message": "" }
```
```json
{ "_id": "alerts", "min_score": 80 }
```

## Pourquoi MongoDB ici ?
- Les règles d'alerte et les blocs d'un dashboard n'ont pas tous les mêmes champs.
- Un document contient tout ce qu'une page affiche : pas de jointure.
- Ces données sont modifiées souvent, alors qu'Elasticsearch est fait pour chercher dans des logs qui ne changent presque pas.
