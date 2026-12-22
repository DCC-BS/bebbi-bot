#!/usr/bin/env bash
# Creates the Entra app registrations for the app integration (docs/app-integration.md) in the
# tenant the Azure CLI is signed in to, plus one test user. Meant for a TEST tenant: refuses to
# run unless ENTRA_TENANT_OK names the signed-in tenant id.
#
#   mise run entra:test-setup          (installs the Azure CLI for this task only)
#
# Signs you in with `az login` when needed (ENTRA_TENANT=<id or domain> picks the tenant), then asks
# you to confirm the tenant. Non-interactive runs set ENTRA_TENANT_OK=<tenant id> instead.
#
# Safe to run again: apps are found by name, scope ids are derived from the app id, secrets and the
# test user are created once. The ids and secrets land in .env.entra-test (git-ignored, mode 600).
set -euo pipefail

PREFIX="${PREFIX:-bebbi-test}"
OUT="${OUT:-$(cd "$(dirname "$0")/.." && pwd)/.env.entra-test}"
OWUI_REDIRECT="${OWUI_REDIRECT:-http://localhost:8080/oauth/microsoft/callback}"
GRAPH="https://graph.microsoft.com/v1.0"

az() { command az "$@" 2> >(grep -v -E "SyntaxWarning|^\s+\"\"\"|using brackets|^WARNING: (Preview|Please run|The command requires)" >&2); }

if ! az account show -o none 2>/dev/null; then
  az login ${ENTRA_TENANT:+--tenant "$ENTRA_TENANT"} -o none
fi
TENANT="$(az account show --query tenantId -o tsv)"
if [ "${ENTRA_TENANT_OK:-}" != "$TENANT" ]; then
  echo "Signed in to tenant $TENANT ($(az account show --query user.name -o tsv))." >&2
  if [ -t 0 ]; then
    echo "This creates app registrations and a test user there. Use a TEST tenant, never production." >&2
    read -r -p "Type the tenant id to continue: " answer
    [ "$answer" = "$TENANT" ] || { echo "Aborted." >&2; exit 1; }
  else
    echo "Set ENTRA_TENANT_OK=$TENANT to confirm that this is a test tenant." >&2
    exit 1
  fi
fi
DOMAIN="$(az rest --method get --url "$GRAPH/domains" --query "value[?isDefault].id | [0]" -o tsv)"

touch "$OUT"; chmod 600 "$OUT"
kv_get() { grep -E "^$1=" "$OUT" | tail -1 | cut -d= -f2- || true; }
kv_set() { grep -v -E "^$1=" "$OUT" > "$OUT.tmp" || true; echo "$1=$2" >> "$OUT.tmp"; mv "$OUT.tmp" "$OUT"; chmod 600 "$OUT"; }

# id of the app registration named $1, created if missing
ensure_app() {
  local id
  id="$(az ad app list --display-name "$1" --query "[0].appId" -o tsv)"
  if [ -z "$id" ]; then
    id="$(az ad app create --display-name "$1" --sign-in-audience AzureADMyOrg --query appId -o tsv)"
  fi
  echo "$id"
}
obj_of() { az ad app show --id "$1" --query id -o tsv; }
# stable per app and scope: a name-based (SHA-1) UUID, so a rerun patches the same ids
scope_id() {
  uv run --no-project --quiet python -I -c 'import hashlib,sys;h=bytearray(hashlib.sha1(sys.argv[1].encode()).digest()[:16]);h[6]=(h[6]&15)|80;h[8]=(h[8]&63)|128;x=h.hex();print("-".join([x[:8],x[8:12],x[12:16],x[16:20],x[20:]]))' "$1.$2"
}
patch_app() { az rest --method PATCH --url "$GRAPH/applications/$1" --headers "Content-Type=application/json" --body "$2" -o none; }
scope_json() { # id value title description
  printf '{"id":"%s","value":"%s","type":"User","isEnabled":true,"adminConsentDisplayName":"%s","adminConsentDescription":"%s","userConsentDisplayName":"%s","userConsentDescription":"%s"}' \
    "$1" "$2" "$3" "$4" "$3" "$4"
}
ensure_sp() { az ad sp show --id "$1" -o none 2>/dev/null || az ad sp create --id "$1" -o none; }

echo "Tenant $TENANT ($DOMAIN), prefix $PREFIX"
BACK="$(ensure_app "$PREFIX-textmate-backend")"
FRONT="$(ensure_app "$PREFIX-textmate-frontend")"
OWUI="$(ensure_app "$PREFIX-openwebui")"
BACK_OBJ="$(obj_of "$BACK")"; FRONT_OBJ="$(obj_of "$FRONT")"; OWUI_OBJ="$(obj_of "$OWUI")"
BACK_SCOPE="$(scope_id "$BACK" user_impersonation)"
FRONT_SCOPE="$(scope_id "$FRONT" access_as_user)"

# Scopes first, pre-authorizations second: Graph rejects a pre-authorization that names a scope
# created in the same request.
# Backend: exposes user_impersonation.
patch_app "$BACK_OBJ" "{
  \"identifierUris\":[\"api://$BACK\"],
  \"api\":{\"requestedAccessTokenVersion\":2,
    \"oauth2PermissionScopes\":[$(scope_json "$BACK_SCOPE" user_impersonation "Access TextMate as the user" "Allows the app to call the TextMate backend on behalf of the signed-in user.")]}
}"
# Frontend: exposes access_as_user (what the assistant's login asks for), may call the backend.
patch_app "$FRONT_OBJ" "{
  \"identifierUris\":[\"api://$FRONT\"],
  \"api\":{\"requestedAccessTokenVersion\":2,
    \"oauth2PermissionScopes\":[$(scope_json "$FRONT_SCOPE" access_as_user "Use TextMate as the user" "Allows the assistant to use TextMate on behalf of the signed-in user.")]},
  \"requiredResourceAccess\":[{\"resourceAppId\":\"$BACK\",\"resourceAccess\":[{\"id\":\"$BACK_SCOPE\",\"type\":\"Scope\"}]}]
}"
# Pre-authorized clients get the scope without a consent prompt: the frontend for the backend,
# the assistant's login app for the frontend.
patch_app "$BACK_OBJ" "{\"api\":{\"preAuthorizedApplications\":[{\"appId\":\"$FRONT\",\"delegatedPermissionIds\":[\"$BACK_SCOPE\"]}]}}"
patch_app "$FRONT_OBJ" "{\"api\":{\"preAuthorizedApplications\":[{\"appId\":\"$OWUI\",\"delegatedPermissionIds\":[\"$FRONT_SCOPE\"]}]}}"

# Assistant login app (Open WebUI): web redirect, TextMate scope plus the sign-in basics of Graph.
patch_app "$OWUI_OBJ" "{
  \"web\":{\"redirectUris\":[\"$OWUI_REDIRECT\"]},
  \"requiredResourceAccess\":[
    {\"resourceAppId\":\"$FRONT\",\"resourceAccess\":[{\"id\":\"$FRONT_SCOPE\",\"type\":\"Scope\"}]},
    {\"resourceAppId\":\"00000003-0000-0000-c000-000000000000\",\"resourceAccess\":[
      {\"id\":\"37f7f235-527c-4136-accd-4a02d197296e\",\"type\":\"Scope\"},
      {\"id\":\"64a6cdd6-aab1-4aaf-94b8-3cc8405e90d0\",\"type\":\"Scope\"},
      {\"id\":\"14dad69e-099b-42c9-810b-d002981feec1\",\"type\":\"Scope\"},
      {\"id\":\"e1fe6dd8-ba31-4d61-89e7-88639da4683d\",\"type\":\"Scope\"}]}]
}"

for app in "$BACK" "$FRONT" "$OWUI"; do ensure_sp "$app"; done

# Secrets only once: a rerun must not add more.
if [ -z "$(kv_get FRONTEND_CLIENT_SECRET)" ]; then
  kv_set FRONTEND_CLIENT_SECRET "$(az ad app credential reset --id "$FRONT" --append --display-name "$PREFIX" --years 1 --query password -o tsv)"
fi
if [ -z "$(kv_get OPENWEBUI_CLIENT_SECRET)" ]; then
  kv_set OPENWEBUI_CLIENT_SECRET "$(az ad app credential reset --id "$OWUI" --append --display-name "$PREFIX" --years 1 --query password -o tsv)"
fi

# Tenant-wide consent for what the exchange and the login need (the new objects take a moment to replicate).
sleep 15
az ad app permission admin-consent --id "$FRONT" -o none
az ad app permission admin-consent --id "$OWUI" -o none

# One test user without MFA, for the smoke test (password grant). Created once.
USER_UPN="$PREFIX-user@$DOMAIN"
if [ -z "$(kv_get TEST_USER_PASSWORD)" ]; then
  PASSWORD="Aa1-$(openssl rand -hex 12)"
  az ad user create --display-name "Bebbi Test User" --user-principal-name "$USER_UPN" --password "$PASSWORD" \
    --force-change-password-next-sign-in false -o none
  kv_set TEST_USER_PASSWORD "$PASSWORD"
fi

kv_set TENANT_ID "$TENANT"
kv_set BACKEND_CLIENT_ID "$BACK"
kv_set FRONTEND_CLIENT_ID "$FRONT"
kv_set OPENWEBUI_CLIENT_ID "$OWUI"
kv_set TEST_USER_UPN "$USER_UPN"
kv_set OPENWEBUI_SCOPE "\"openid email profile api://$FRONT/access_as_user\""
echo "Done. Ids and secrets are in $OUT"
