#!/bin/bash
# Sauvegarde le dashboard NEXORA depuis Kibana, pour le versionner dans Git.
# Usage : bash kibana/export.sh
set -e
KIBANA="${KIBANA_URL:-http://localhost:5601}"
DIR="$(cd "$(dirname "$0")" && pwd)"
TMP="$(mktemp)"

curl -fsS -X POST "$KIBANA/api/saved_objects/_export" \
  -H "kbn-xsrf: true" -H "Content-Type: application/json" \
  -d '{"objects":[{"type":"dashboard","id":"nexora-dashboard"}],"includeReferencesDeep":true}' \
  -o "$TMP"
mv "$TMP" "$DIR/nexora_dashboard.ndjson"
echo "Export OK : $(wc -l < "$DIR/nexora_dashboard.ndjson") lignes"
