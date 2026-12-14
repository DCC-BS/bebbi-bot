"""The janitor's settings: per stage from the environment, fixed ones below them.

Elsewhere, one file each:
- governance deadlines, reminder intervals and report limits: bebbi_bot_governance/policy.py (shared with the
  governance page in the Open WebUI image);
- the text of every mail: bebbi_bot_governance/mail_texts.py (shared with the governance page);
- the model policy (capabilities and builtin tools user models may enable): models.py.

Code reads them as config.NAME, so a test changes a setting in one place.
"""

import os
import re

from bebbi_bot_governance import policy


def database_url() -> str:
    """A role of its own for the janitor (seeder/README.md "Database role"); without it, Open WebUI's DATABASE_URL."""
    return os.environ.get("JANITOR_DATABASE_URL", "").strip() or os.environ.get("DATABASE_URL", "")


DATABASE_URL = database_url()


def _flag(name: str, default: str) -> bool:
    """A dry-run switch: only an explicit false/0/no turns it off, so a typo stays dry."""
    return os.environ.get(name, default).strip().lower() not in ("false", "0", "no")


DRY_RUN = _flag("DRY_RUN", "true")
MIN_AGE_HOURS = float(os.environ.get("MIN_AGE_HOURS", "24"))
MAX_DELETE = int(os.environ.get("MAX_DELETE", "1000"))
# Rows of the deletion audit log (bebbi_bot_janitor_audit) older than this are pruned; 0 keeps them all.
AUDIT_RETENTION_DAYS = float(os.environ.get("AUDIT_RETENTION_DAYS", "400"))
VECTOR_RECHECK_SECONDS = float(os.environ.get("VECTOR_RECHECK_SECONDS", "300"))
RETENTION_DAYS = float(os.environ.get("RETENTION_DAYS", "0"))
RETENTION_NOTICE_DAYS = float(os.environ.get("RETENTION_NOTICE_DAYS", "14"))
# Retention alone in dry run (logs who would be warned and what deleted), for the rollout.
RETENTION_DRY_RUN = _flag("RETENTION_DRY_RUN", "false")
MAX_NOTICES = int(os.environ.get("MAX_NOTICES", "500"))
SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
SMTP_PORT = int(os.environ.get("SMTP_PORT", "25") or "25")
# Fail instead of sending in clear text when the relay on SMTP_PORT (not 465) offers no STARTTLS. Off by default:
# STARTTLS is used whenever it is offered.
SMTP_REQUIRE_TLS = os.environ.get("SMTP_REQUIRE_TLS", "false").strip().lower() in ("true", "1", "yes")
MAIL_FROM = os.environ.get("MAIL_FROM", "").strip()
WEBUI_URL = os.environ.get("WEBUI_URL", "").strip()
GOVERNANCE_DRY_RUN = _flag("GOVERNANCE_DRY_RUN", "false")
# Longest a single SQL statement may run: a number with a unit, us, ms, s, min, h or d (Postgres's statement_timeout;
# a bare number would mean milliseconds, so it is refused). A statement that takes longer fails its step, which rolls
# back and is retried on the next run. The reference scans of the file and vector steps are the slowest statements;
# each run logs how long they took. Kubernetes stops the whole run after janitor.maxRunSeconds (3 h).
STATEMENT_TIMEOUT = os.environ.get("JANITOR_STATEMENT_TIMEOUT", "").strip() or "1h"
BEBBI_BOT_GOVERNANCE_REPORT_TO = os.environ.get("BEBBI_BOT_GOVERNANCE_REPORT_TO", "").strip()
# Same variable and default as the governance page (bebbi_bot_governance/policy.py).
KNOWLEDGE_ADMIN_GROUP = policy.knowledge_admin_group()

# --- Fixed --------------------------------------------------------------------------------------------------------
# Chat retention (retention.py has the whole procedure): a user gets at most one notice per this many days, so a
# notice also lists the chats that reach the limit in the following interval; a refused address waits as long.
NOTICE_INTERVAL_DAYS = 7
# Chats listed in one notice; only those count as noticed, the rest follow in the next notice.
NOTICE_LIST_LIMIT = 50
# A lock the janitor waits for longer than this (a chat being written, say) fails the statement instead of queueing
# Open WebUI's own writes behind it.
LOCK_TIMEOUT = "10s"
# Ends the session if the janitor hangs inside a transaction. Longer than any mail loop between two commits.
IDLE_IN_TRANSACTION_TIMEOUT = "30min"


def dry_tag(dry: bool | None = None) -> str:
    return " [dry run]" if (DRY_RUN if dry is None else dry) else ""


def _dry() -> str:
    return dry_tag()


def capped_tag(count: int) -> str:
    """Log suffix when a step deletes only MAX_DELETE of `count` rows this run."""
    return f" (deleting {MAX_DELETE} this run, MAX_DELETE)" if count > MAX_DELETE else ""


def s3_settings() -> dict[str, str | None]:
    """Read S3 storage settings from the environment."""
    return {
        "provider": os.environ.get("STORAGE_PROVIDER", "s3"),
        "bucket": os.environ.get("S3_BUCKET_NAME", ""),
        "endpoint_url": os.environ.get("S3_ENDPOINT_URL") or None,
        "region_name": os.environ.get("S3_REGION_NAME") or None,
        "access_key_id": os.environ.get("S3_ACCESS_KEY_ID") or None,
        "secret_access_key": os.environ.get("S3_SECRET_ACCESS_KEY") or None,
        "addressing_style": os.environ.get("S3_ADDRESSING_STYLE", "auto"),
        "key_prefix": os.environ.get("S3_KEY_PREFIX", ""),
    }


# Postgres's units for statement_timeout, in milliseconds; it holds at most 2^31 - 1 ms (~24.8 days).
_MS = {"us": 0.001, "ms": 1, "s": 1000, "min": 60_000, "h": 3_600_000, "d": 86_400_000}
_MAX_MS = 2**31 - 1


def statement_timeout_error() -> str | None:
    """Why JANITOR_STATEMENT_TIMEOUT is not a limit Postgres takes (a number with a unit, more than 0 and at most
    ~24 days; 0 would switch the limit off, a bare number mean milliseconds), or None."""
    m = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*(us|ms|s|min|h|d)", STATEMENT_TIMEOUT)
    if m and 1 <= float(m.group(1)) * _MS[m.group(2)] <= _MAX_MS:
        return None
    return (
        f"JANITOR_STATEMENT_TIMEOUT={STATEMENT_TIMEOUT!r} is not a limit between 1ms and 24d with a unit"
        " (us, ms, s, min, h, d), e.g. 1h"
    )
