#!/bin/bash
# Installe le dashboard NEXORA dans Kibana. Lance automatiquement par docker compose (kibana-setup).
# Un dashboard deja present est garde. Pour le remplacer : OVERWRITE=true bash kibana/import.sh
set -e
KIBANA="${KIBANA_URL:-http://localhost:5601}"
DIR="$(cd "$(dirname "$0")" && pwd)"

curl -fsS -X POST "$KIBANA/api/saved_objects/_import?overwrite=${OVERWRITE:-false}" \
  -H "kbn-xsrf: true" \
  -F "file=@$DIR/nexora_dashboard.ndjson"
echo

# Des barres plus larges et plus lisibles pour les dates (25 au lieu de 50 par graphique).
curl -sS -o /dev/null -X POST "$KIBANA/api/kibana/settings" \
  -H "kbn-xsrf: true" -H "Content-Type: application/json" \
  -d '{"changes":{"histogram:barTarget":25}}' || true
