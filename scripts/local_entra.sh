#!/usr/bin/env bash
# Local Bebbi Bot with the Microsoft login of the Entra TEST tenant (mise run up:entra).
# Needs .env.entra-test from `mise run entra:test-setup`. The two apps run on the host (see the printout);
# Open WebUI reaches them through host.docker.internal.
set -euo pipefail
cd "$(dirname "$0")/.."

[ -f .env.entra-test ] || { echo "No .env.entra-test: run 'mise run entra:test-setup' first (test tenant only)." >&2; exit 1; }

TEXTMATE_PORT="${TEXTMATE_PORT:-3000}" TRANSLATOR_PORT="${TRANSLATOR_PORT:-3001}"
export TEXTMATE_MCP_URL="${TEXTMATE_MCP_URL:-http://host.docker.internal:$TEXTMATE_PORT/api/integration/mcp}"
export BS_TRANSLATOR_MCP_URL="${BS_TRANSLATOR_MCP_URL:-http://host.docker.internal:$TRANSLATOR_PORT/api/integration/mcp}"
# The sign-in redirects to WEBUI_URL; the test registrations allow http://localhost:8080 only.
export WEBUI_URL="http://localhost:8080"

compose=(docker compose --env-file .env.entra-test -f compose.local.yml -f compose.entra.yml)
"${compose[@]}" up -d --build --wait
scripts/local_seed.sh

set -a; . ./.env.entra-test; set +a
cat <<MSG

Open WebUI:  http://localhost:8080   sign in with "Microsoft" as $TEST_USER_UPN
             (the password is TEST_USER_PASSWORD in .env.entra-test)

Start the apps on the host (a model backend and the app backends are yours to provide), listening on all interfaces:

  TextMate frontend, port $TEXTMATE_PORT, signed in through the same test tenant:
    NUXT_INTEGRATION_ENABLED=true NUXT_AZURE_AUTH_TENANT_ID=$TENANT_ID NUXT_AZURE_AUTH_CLIENT_ID=$FRONTEND_CLIENT_ID \\
    NUXT_AZURE_AUTH_CLIENT_SECRET=\$FRONTEND_CLIENT_SECRET NUXT_AZURE_AUTH_API_CLIENT_ID=$BACKEND_CLIENT_ID \\
    NUXT_INTEGRATION_APP_URL=http://localhost:$TEXTMATE_PORT PORT=$TEXTMATE_PORT HOST=0.0.0.0 bun run dev
    (NUXT_INTEGRATION_ENABLED needs TextMate PR #256; before it use NUXT_INTEGRATION_CLIENT_ID/_TENANT_ID/_CLIENT_SECRET/_API_CLIENT_ID.)

  Translator frontend, port $TRANSLATOR_PORT (no key, internal only):
    NUXT_INTEGRATION_ENABLED=true NUXT_INTEGRATION_APP_URL=http://localhost:$TRANSLATOR_PORT PORT=$TRANSLATOR_PORT HOST=0.0.0.0 bun run dev

Stop everything and delete the data: mise run down
MSG
