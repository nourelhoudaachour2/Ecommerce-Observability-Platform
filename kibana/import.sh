#!/bin/bash
# Installe le dashboard NEXORA dans Kibana. Lance automatiquement par docker compose (kibana-setup).
# Un dashboard deja present n'est jamais ecrase, donc tes modifications dans Kibana sont gardees.
set -e
KIBANA="${KIBANA_URL:-http://localhost:5601}"
DIR="$(cd "$(dirname "$0")" && pwd)"

curl -fsS -X POST "$KIBANA/api/saved_objects/_import" \
  -H "kbn-xsrf: true" \
  -F "file=@$DIR/nexora_dashboard.ndjson"
echo
