# Seeder and janitor for Open WebUI.
# Entry points in /app, the code in /app/kdkp_seeder/:
# - seed.py (default entrypoint, kdkp_seeder/seeding.py): ArgoCD PostSync Job that pushes
#   content/ into Open WebUI through its REST API. Standard library only.
# - reindex.py (kdkp_seeder/reindex.py): Job started by hand (ArgoCD) that reprocesses every
#   knowledge base file from the original (Docling), re-chunks and re-embeds it, and replaces
#   its knowledge chunks.
# - janitor.py (kdkp_seeder/janitor/): daily CronJob that deletes dangling files and expired
#   chats, enforces the model policy, sends the governance mails, and removes orphans in
#   Postgres, pgvector and S3 (psycopg, boto3).
# See seeder/README.md.
# Pinned by digest (multi-arch index); Renovate bumps tag and digest together.
FROM python:3.14-alpine@sha256:601e99e090cb08c2784a42395487709500bc39930307fe72f3f11a8f3c430762

ARG UID=1000
ARG GID=1000

# Keep in sync with uv.lock.
RUN pip install --no-cache-dir "psycopg[binary]==3.3.6" "boto3==1.43.102"

# The IT BS root CAs for the internal S3 endpoints (s3-*.bs.ch), Postgres and SMTP come from
# the tenant trust bundle Kubernetes mounts (ConfigMap pki-ca-bundle, SSL_CERT_FILE etc.).
# tzdata: mails give dates in Europe/Zurich, like the governance page.
RUN apk add --no-cache ca-certificates tzdata

# The Jobs run with readOnlyRootFilesystem.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    CONTENT_ROOT=/content

COPY seed.py janitor.py reindex.py /app/
COPY kdkp_seeder/ /app/kdkp_seeder/
# The governance manager's settings and due status (policy.py, org.py), mail texts and mail building (mail_texts.py,
# mail.py) from the Open WebUI image's hook, so the janitor's mails and report follow the page. Passed in as a named
# build context:
#   docker build --build-context governance=image/site-packages/bebbi_bot_governance --build-context repo=. seeder/
COPY --from=governance __init__.py org.py policy.py mail.py mail_texts.py /app/bebbi_bot_governance/
COPY content/ /content/

# License texts (NOTICE), from the repository root as the named build context `repo`: content/configs/tasks.json holds
# prompt templates adapted from Open WebUI, so the image carries the Open WebUI license next to ours and the notices.
COPY --from=repo LICENSES/ /licenses/
COPY --from=repo LICENSE /licenses/bebbi-bot-LICENSE
COPY --from=repo NOTICE /licenses/NOTICE

USER ${UID}:${GID}

ENTRYPOINT ["python3", "/app/seed.py"]
