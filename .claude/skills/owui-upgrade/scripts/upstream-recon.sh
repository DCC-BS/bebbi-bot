#!/usr/bin/env bash
# Upstream recon for an Open WebUI upgrade: writes the raw material the upgrade
# dossier is built from. Read-only against upstream; never builds or runs it.
#
#   upstream-recon.sh FROM TO OUT_DIR      e.g. upstream-recon.sh v0.11.4 v0.12.3 /tmp/x/recon
#
# K8S_VALUES names the folder with the helm values of the deployment (apps/ki-app-openweb-ui of the private
# deployment repository). Without it ours-not-upstream.txt is not written.
#
# OUT_DIR/
#   owui/                     blobless clone of open-webui (reused on later runs)
#   changelog.md              CHANGELOG entries after FROM up to TO
#   changelog-changed.md      only the "### Changed" sections (breaking/behaviour changes)
#   env-added.txt             env vars read by the backend at TO but not at FROM
#   env-removed.txt           env vars read at FROM but no longer at TO
#   env-defaults-TO.txt       NAME<TAB>default for every getenv/environ.get at TO (first hit)
#   ours-not-upstream.txt     env vars our helm values set that TO no longer reads
#   use-slim-FROM.txt / -TO.txt   every USE_SLIM gate (file:line:code)
#   requirements.diff         backend/requirements*.txt diff
#   access-checks.txt         ENABLE_ADMIN_CHAT_ACCESS / BYPASS_ADMIN_ACCESS_CONTROL uses at TO
#   builtin-tools-TO.txt      builtin tool function names at TO (tools/builtin.py)
#   builtin-tools.diff        builtin tool names FROM vs TO
#   migrations.txt            new alembic/peewee migration files
#   routers-stat.txt          diffstat of backend routers/models/utils (where API changes hide)
#   chart-versions.txt        helm chart versions whose appVersion matches TO
#   license.diff              LICENSE, LICENSE_HISTORY and CONTRIBUTOR_LICENSE_AGREEMENT FROM vs TO (empty: same terms)
set -euo pipefail
export LC_ALL=C
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

FROM=${1:?FROM tag, e.g. v0.11.4}
TO=${2:?TO tag, e.g. v0.12.3}
OUT=${3:?output dir}
K8S_VALUES=${K8S_VALUES:-}

mkdir -p "$OUT"
cd "$OUT"
if [ ! -d owui/.git ]; then
  git clone -q --filter=blob:none --no-checkout https://github.com/open-webui/open-webui.git owui
else
  git -C owui fetch -q --tags origin
fi
G="git -C owui"
$G rev-parse -q --verify "refs/tags/$FROM" >/dev/null || { echo "unknown tag $FROM" >&2; exit 1; }
$G rev-parse -q --verify "refs/tags/$TO" >/dev/null || { echo "unknown tag $TO" >&2; exit 1; }

# --- Changelog -------------------------------------------------------------
from_ver=${FROM#v}
$G show "$TO:CHANGELOG.md" | awk -v stop="## [$from_ver]" 'index($0, stop)==1 {done=1} !done {print}' \
  | sed -n '/^## \[/,$p' > changelog.md
awk '/^## \[/ {ver=$0} /^### Changed/ {on=1; print ver; next} /^##/ {on=0} on' changelog.md > changelog-changed.md

# --- Env vars --------------------------------------------------------------
python3 "$HERE/env_names.py" owui "$FROM" > .envd-from
python3 "$HERE/env_names.py" owui "$TO" > env-defaults-TO.txt
cut -f1 .envd-from | sort -u > .env-from
cut -f1 env-defaults-TO.txt | sort -u > .env-to
comm -13 .env-from .env-to > env-added.txt
comm -23 .env-from .env-to > env-removed.txt

if [ -n "$K8S_VALUES" ] && [ -d "$K8S_VALUES" ]; then
  grep -hoE "^[[:space:]]*- name: [A-Z][A-Z0-9_]*$" "$K8S_VALUES"/*.yaml 2>/dev/null \
    | awk '{print $3}' | sort -u > .ours
  comm -23 .ours .env-to > ours-not-upstream.txt   # includes DCC_* hooks and proxy/CA vars by design
else
  echo "K8S_VALUES is unset or not a folder: ours-not-upstream.txt not written" >&2
fi

# --- Slim gates, access checks, builtin tools ------------------------------
$G grep -n "USE_SLIM" "$FROM" -- backend/open_webui | sed "s/^$FROM://" > "use-slim-$FROM.txt" || true
$G grep -n "USE_SLIM" "$TO" -- backend/open_webui | sed "s/^$TO://" > "use-slim-$TO.txt" || true
$G grep -n -E "ENABLE_ADMIN_CHAT_ACCESS|BYPASS_ADMIN_ACCESS_CONTROL" "$TO" -- backend/open_webui \
  | sed "s/^$TO://" > access-checks.txt || true
builtin_names() {
  $G show "$1:backend/open_webui/tools/builtin.py" 2>/dev/null | grep -oE "^async def [a-z_]+|^def [a-z_]+" \
    | awk '{print $NF}' | grep -v '^_' | sort -u
}
builtin_names "$FROM" > .bt-from
builtin_names "$TO" > "builtin-tools-$TO.txt"
diff .bt-from "builtin-tools-$TO.txt" > builtin-tools.diff || true

# --- Dependencies, migrations, API surface ---------------------------------
$G diff "$FROM" "$TO" -- backend/requirements.txt backend/requirements-slim.txt > requirements.diff || true
$G diff --name-status "$FROM" "$TO" -- backend/open_webui/migrations backend/open_webui/internal/migrations \
  | grep '^A' > migrations.txt || true
$G diff --stat=200 "$FROM" "$TO" -- backend/open_webui/routers backend/open_webui/models \
  backend/open_webui/utils backend/open_webui/socket backend/open_webui/storage > routers-stat.txt

# --- License -----------------------------------------------------------------
$G diff "$FROM" "$TO" -- LICENSE LICENSE_HISTORY CONTRIBUTOR_LICENSE_AGREEMENT > license.diff || true

# --- Helm chart --------------------------------------------------------------
if command -v helm >/dev/null; then
  helm repo add open-webui https://helm.openwebui.com/ >/dev/null 2>&1 || true
  helm repo update open-webui >/dev/null 2>&1 || true
  helm search repo open-webui/open-webui --versions -o json 2>/dev/null \
    | python3 "$HERE/chart_versions.py" "$TO" > chart-versions.txt
fi

rm -f .envd-from .env-from .env-to .ours .bt-from
wc -l changelog.md env-added.txt env-removed.txt "use-slim-$TO.txt" builtin-tools.diff migrations.txt license.diff 2>/dev/null
echo "recon written to $OUT"
