#!/usr/bin/env bash
# Test de charge avec Locust. Exemple : bash scripts/load_test.sh 100 2m
set -euo pipefail
cd "$(dirname "$0")/.."

USERS="${1:-100}"
DURATION="${2:-2m}"
LOAD_PASSWORD="Load1$(openssl rand -hex 12)"
export LOAD_PASSWORD

load_user() {
  docker compose exec -T -e LOAD_PASSWORD webapp python - "$1" < scripts/load_user.py
}

# L'utilisateur provisoire et ses recherches sont supprimes a la fin, meme en cas d'erreur
trap 'load_user delete' EXIT
load_user create

docker run --rm --network ecommerce-observability_obs-net \
  --user "$(id -u):$(id -g)" \
  -e LOAD_EMAIL=load-test@example.com -e LOAD_PASSWORD \
  -v "$PWD/tests/load:/load:ro" -v "$PWD/docs/TESTS:/reports" \
  locustio/locust -f /load/locustfile.py --headless --only-summary \
  --host http://webapp:5000 --users "$USERS" --spawn-rate 10 --run-time "$DURATION" \
  --html "/reports/Charge_${USERS}_utilisateurs.html" || true

echo "Report: docs/TESTS/Charge_${USERS}_utilisateurs.html"
