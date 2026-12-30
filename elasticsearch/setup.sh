#!/bin/bash
# Installe l'index template puis cree l'index logs-ecommerce s'il n'existe pas.
set -e
ES="${ES_URL:-http://elasticsearch:9200}"
INDEX="logs-ecommerce"

curl -fsS -X PUT "$ES/_index_template/logs-ecommerce-template" \
  -H "Content-Type: application/json" \
  -d @"$(dirname "$0")/logs-ecommerce-template.json"
echo " <- template installe"

if curl -fsS -I "$ES/$INDEX" > /dev/null 2>&1; then
  echo "Index $INDEX deja present"
else
  curl -fsS -X PUT "$ES/$INDEX"
  echo " <- index $INDEX cree"
fi
