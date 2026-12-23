#!/usr/bin/env bash
# Only copy source files. Never read credentials or volumes of an existing stack.
set -euo pipefail
cd "$(dirname "$0")"
work=$(mktemp -d)
cp Dockerfile compose.yaml requirements.txt *.py schema.sql "$work/"
cp -R migrations "$work/"
cd "$work"
unset COMPOSE_FILE COMPOSE_ENV_FILES
export COMPOSE_PROJECT_NAME="sqcheck_$(python3 -c 'import secrets; print(secrets.token_hex(8))')"
export POSTGRES_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_hex())')"
export API_TOKEN="$(python3 -c 'import secrets; print(secrets.token_hex())')"
export API_PORT=0
cleanup() {
    docker compose down --volumes --rmi local
    rm -rf "$work"
}
trap cleanup EXIT
docker compose up -d --wait --wait-timeout 120 --build
docker compose exec -T api python - <<'PY'
import os
import json
from urllib.request import Request, urlopen
from urllib.error import HTTPError

base = "http://127.0.0.1:8000"
with urlopen(base + "/health", timeout=5) as response:
    assert json.load(response)["status"] == "ok"
auth = {"Authorization": "Bearer " + os.environ["API_TOKEN"]}
with urlopen(Request(base + "/v1/inventory", headers=auth), timeout=5) as response:
    assert json.load(response)["search_runs"] == 0
try:
    urlopen(base + "/v1/captures/test/normalizations", timeout=5)
except HTTPError as exc:
    assert exc.code == 401, exc.code
else:
    raise RuntimeError("Unauthenticated request accepted")
print("Clean Compose deployment passed")
PY
