#!/usr/bin/env bash
# Seeds the local stack of compose.local.yml. Credentials, first match wins:
#   OWUI_API_KEY                      an admin API key (Settings > Account > API keys)
#   OWUI_EMAIL + OWUI_PASSWORD        your admin account; the script makes an API key
#   neither                           admin@local.test / local-admin, created if the database has no user yet
set -euo pipefail
cd "$(dirname "$0")/.."
BASE="${OWUI_BASE_URL:-http://localhost:8080}"
EMAIL="${OWUI_EMAIL:-admin@local.test}" PASSWORD="${OWUI_PASSWORD:-local-admin}"

if [ -z "${OWUI_API_KEY:-}" ]; then

login() {  # prints "<role> <token>" or nothing
    curl -s "$BASE/api/v1/auths/$1" -H 'content-type: application/json' \
        -d "{\"name\":\"Admin\",\"email\":\"$EMAIL\",\"password\":\"$PASSWORD\"}" | jq -r 'select(.token) | "\(.role) \(.token)"'
}
session=$(login signin)
[ -n "$session" ] || [ "$(curl -s "$BASE/api/config" | jq -r .onboarding)" != true ] || session=$(login signup)  # only the first signup is an admin
role=${session%% *} token=${session#* }
if [ -z "$session" ] || [ "$role" != admin ]; then
    echo "No admin login as $EMAIL (role: ${role:-none}). The database has another admin: set OWUI_EMAIL and OWUI_PASSWORD (or OWUI_API_KEY) in .env.local, or run mise run down to start empty." >&2
    exit 1
fi

key=$(curl -s -X POST "$BASE/api/v1/auths/api_key" -H "authorization: Bearer $token" \
    | jq -r '.api_key // empty')
[ -n "$key" ] || key=$(curl -s "$BASE/api/v1/auths/api_key" -H "authorization: Bearer $token" \
    | jq -r '.api_key // empty')
[ -n "$key" ] || { echo "Could not create an API key" >&2; exit 1; }
export OWUI_API_KEY="$key"
fi

docker compose -f compose.local.yml --profile seed run --rm --build seeder
echo "Seeded."
