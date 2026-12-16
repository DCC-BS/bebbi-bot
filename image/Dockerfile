# Plain upstream release tag (v0.13.5). We build on the slim variant only; see
# "Slim base image" in docs/image.md for why and what the deployment must provide.
ARG OPEN_WEBUI_VERSION=v0.13.5

# Governance page (governance_ui/, Nuxt with @dcc-bs/common-ui.bs.js), built to static files that
# Open WebUI serves at /bebbi-bot/governance/ (docs/governance.md). Same base image and toolchain pinning
# (governance_ui/mise.toml) as the other DCC Nuxt apps.
FROM ghcr.io/dcc-bs/dcc-docker-images/mise:13-slim AS governance-ui
ENV NODE_ENV=production
ENV DOCKER_BUILD=1
ENV NODE_OPTIONS="--max-old-space-size=4096"
WORKDIR /ui
COPY governance_ui/mise.toml governance_ui/package.json governance_ui/bun.lock governance_ui/bunfig.toml ./
# postinstall would run nuxt prepare before the sources are there; the build prepares itself.
RUN mise trust -a && mise install && mise exec -- bun install --frozen-lockfile --ignore-scripts
COPY governance_ui/ ./
# The deployment's NUXT_PUBLIC_USER_DOCS_URL, passed as a build secret (build-and-push.yml): the
# intranet user docs the page links (default empty; docs/governance.md, "Configuration").
ARG NUXT_PUBLIC_USER_DOCS_URL=""
ENV NUXT_PUBLIC_USER_DOCS_URL=${NUXT_PUBLIC_USER_DOCS_URL}
RUN mise run build

FROM ghcr.io/open-webui/open-webui:${OPEN_WEBUI_VERSION}-slim
# Re-declared so build steps below can read it (an ARG before FROM is out of scope after it).
ARG OPEN_WEBUI_VERSION

ARG UID=1001
ARG GID=1001

# Upstream ends on USER 0:0, but do not rely on it.
USER 0

# Fails the build when Tether (any user attaching their own computer, models and tool servers) moved to a place the
# tether_block hook does not guard (docs/image.md, "Tether"). Runs first, before the slow layers.
RUN --mount=type=bind,source=image/build/check-tether.py,target=/tmp/check-tether.py \
    python3 /tmp/check-tether.py /app/backend/open_webui

# No baked-in CA certificates: Kubernetes mounts the tenant trust bundle (ConfigMap
# pki-ca-bundle) at /etc/ssl/tenant-ca and sets SSL_CERT_FILE, REQUESTS_CA_BUNDLE, ...
# (the deployment values, apps/ki-app-openweb-ui).

# The office tools are tested against these versions (pyproject.toml dev dependencies);
# the edit tools reach into their XML internals, so a new major version must be tested first.
# markdown-it-py (kdkp_office's markdown parser) comes with the base image.
RUN pip install --no-cache-dir python-docx==1.2.0 openpyxl==3.1.5 python-pptx==1.0.2 weasyprint==70.0 \
    mdit-py-plugins==0.6.1 latex2mathml==3.81.1 mathml2omml==0.0.2

# Headless LibreOffice for the document tools: render .docx/.pptx pages for the model
# to look at, and recalculate edited workbooks so edit_xlsx can report formula
# results. Needs a LibreOffice that knows XLOOKUP, LET and other functions Excel users
# write: 25.2 from the release's own repository on Debian 13 (trixie, Open WebUI 0.12.4),
# bookworm-backports on Debian 12 (bookworm itself has 7.4). The crosextra and
# liberation fonts are metric-compatible with Calibri, Cambria, Arial and Times New
# Roman, so text wraps in the rendering as it does in Office. pypdfium2 turns PDF
# pages into images without system libraries. Adds ~420 MB; see docs/office-documents.md. The Pango
# libraries and fonts are for WeasyPrint (create_pdf), about 5 MB.
RUN . /etc/os-release && \
    if [ "$VERSION_CODENAME" = bookworm ]; then \
        echo "deb http://deb.debian.org/debian bookworm-backports main" > /etc/apt/sources.list.d/backports.list; \
        LO_RELEASE="-t bookworm-backports"; \
    fi && \
    apt-get update && \
    apt-get install -y --no-install-recommends $LO_RELEASE \
        libreoffice-writer-nogui libreoffice-impress-nogui libreoffice-calc-nogui && \
    apt-get install -y --no-install-recommends \
        fonts-crosextra-carlito fonts-crosextra-caladea fonts-liberation2 fonts-dejavu-core \
        libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 && \
    rm -rf /var/lib/apt/lists/* && \
    pip install --no-cache-dir pypdfium2==5.13.0

# Bake office and PDF wheels into the browser Pyodide runtime. This static
# asset overlay writes to /app/build/pyodide/. Open WebUI source is not patched
# and the frontend is not rebuilt. The backend pip install does not affect browser Pyodide.
#
# generate-pyodide-prompt.py renders the code interpreter prompt from the same manifest
# into site-packages, where sitecustomize.py loads it. The prompt generator reads the
# lock file written by bundle-pyodide-packages.py, so execution order matters.
COPY image/build/pyodide/ /tmp/pyodide-overlay/
RUN python3 /tmp/pyodide-overlay/bundle-pyodide-packages.py && \
    python3 /tmp/pyodide-overlay/generate-pyodide-prompt.py && \
    rm -rf /tmp/pyodide-overlay

# Our Python additions: image/site-packages/ is copied as it is, so the repository and the image have the
# same layout. Copied late, so a change here does not rebuild the LibreOffice layer.
# sitecustomize.py registers every import hook in its HOOKS table (with env flags and docs references; see
# docs/image.md). Shared helpers (kdkp_office/, kdkp_web_utils.py, kdkp_metrics.py) and bebbi_bot_governance/
# live alongside the hooks under image/site-packages/.
# The target is the interpreter's own site-packages (sysconfig purelib, as generate-pyodide-prompt.py uses), so a
# Python bump in the base image cannot leave the hooks in a directory nobody imports from; the last line fails the
# build unless Python picked up our sitecustomize from there.
RUN --mount=type=bind,source=image/site-packages,target=/tmp/kdkp-site-packages \
    --mount=type=bind,from=governance-ui,source=/ui/.output/public,target=/tmp/kdkp-governance-ui \
    site="$(python3 -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')" && \
    cp -R /tmp/kdkp-site-packages/. "$site/" && \
    mkdir -p "$site/bebbi_bot_governance/ui" && \
    cp -R /tmp/kdkp-governance-ui/. "$site/bebbi_bot_governance/ui/" && \
    (cd /tmp/kdkp-site-packages && find . -name "*.py") | sed "s|^\.|$site|" | xargs python3 -m compileall -q && \
    python3 -c "import sys, sitecustomize; assert sitecustomize.__file__.startswith(sys.argv[1]), sitecustomize.__file__" "$site"

# Our static files (image/static/): Open WebUI copies /app/build/static to /static at startup (config.py), so
# /app/build/static/kdkp/x is served at /static/kdkp/x. Holds the icon of the Deep Research Word action
# (docs/deep-research.md): a URL, because a data-URI icon rides in every chat request and trips the Airlock WAF.
# loader.js replaces upstream's empty one, which app.html loads on every page: it loads kdkp/feedback.js (the
# feedback button, docs/feedback.md), adds the download buttons for files in chats (docs/file-downloads.md) and
# reports requests the Airlock WAF blocked (docs/waf-reports.md).
COPY image/static/ /app/build/static/

# The immutable build tag (BUILD_TAG, passed by build-and-push.yml; empty in local builds). loader.js shows it as
# a badge in the UI, so a rolled-out deployment is recognizable (docs/image.md, "Build tag badge").
ARG BUILD_TAG=""
RUN printf '{"build": "%s"}\n' "$BUILD_TAG" > /app/build/static/kdkp/build-tag.json

# No baked-in proxy env: HTTP_PROXY, HTTPS_PROXY, no_proxy and NO_PROXY are deployment configuration
# (the deployment values, apps/ki-app-openweb-ui/values.yaml; docs/image.md "What slim needs from the deployment").

# License texts (NOTICE): upstream's image holds no copy of the Open WebUI license, and the license asks a
# redistribution in binary form to reproduce it. LICENSES/ holds upstream's license and its license history;
# ours and the notices go next to them.
COPY LICENSES/ /licenses/
COPY LICENSE /licenses/bebbi-bot-LICENSE
COPY NOTICE /licenses/NOTICE

RUN groupadd --gid ${GID} owui_group 2>/dev/null || true && \
    useradd --uid ${UID} --gid ${GID} --no-create-home --shell /sbin/nologin owui_user 2>/dev/null || true

# The runtime user owns only what Open WebUI writes: DATA_DIR (/app/backend/data, a volume in the cluster) and the
# static files it copies at startup (/app/backend/open_webui/static). The application code stays root's, so the server
# process cannot change it. Python cannot write __pycache__ there at runtime, so the bytecode is compiled here.
# Without WEBUI_SECRET_KEY, start.sh would write .webui_secret_key into /app/backend and fail; the deployment sets it.
# The find only touches files that are not readable for everyone (none in upstream's image): a chmod -R over /app
# would copy every file into a new layer.
RUN python3 -m compileall -q -j 0 /app/backend/open_webui && \
    chown -R ${UID}:${GID} /app/backend/data /app/backend/open_webui/static && \
    find /app \( -type d ! -perm -o+rx -o -type f ! -perm -o+r \) -exec chmod a+rX {} +

USER ${UID}:${GID}
