"""Mail: SMTP relay, recipients and message building for the janitor's mails."""

import contextlib
import smtplib
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import getaddresses, parseaddr
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from bebbi_bot_governance import mail_texts as texts
from bebbi_bot_governance.mail import (  # noqa: F401 (re-exported for retention.py and governance.py)
    MAIL_LINE_LIMIT,
    connect,
    first_name,
    mailable,
    message,
    one_line,
    redact as _redact,
)
from kdkp_seeder.janitor import config

# Shared by chat retention and the governance manager: SMTP_HOST/SMTP_PORT (STARTTLS when
# offered, required with SMTP_REQUIRE_TLS; implicit TLS on 465; no login), sender MAIL_FROM.
# SENT; UNDELIVERABLE: the address does not exist; REFUSED: the relay refuses this recipient or message for
# good (policy, an address it cannot take); FAILED: anything else, worth trying again on the next run.
SENT, UNDELIVERABLE, REFUSED, FAILED = "sent", "undeliverable", "refused", "failed"
# Enhanced status codes (RFC 3463) that say the recipient's address does not exist. Other 5.1.x codes are
# about the sender (5.1.7, 5.1.8) or unspecific (5.1.0) and say nothing about the user.
ADDRESS_GONE = frozenset({"5.1.1", "5.1.2", "5.1.3", "5.1.6", "5.1.10"})
# Dates in mails as the users and the governance page see them.
try:
    MAIL_TZ: Any = ZoneInfo("Europe/Zurich")
except ZoneInfoNotFoundError:
    MAIL_TZ = UTC


def _date(epoch: float) -> str:
    # Users can set chat.updated_at to any integer (chat import).
    try:
        return datetime.fromtimestamp(epoch, MAIL_TZ).strftime("%d.%m.%Y")
    except (OverflowError, OSError, ValueError):
        return texts.DATE_UNKNOWN


def mail_config_error() -> str | None:
    if not config.SMTP_HOST:
        return "SMTP_HOST is not set"
    if not config.MAIL_FROM:
        return "MAIL_FROM is not set"
    return None


def _mail(to: str, subject: str, body: str) -> EmailMessage:
    return message(config.MAIL_FROM, to, subject, body)


def _smtp() -> smtplib.SMTP:
    # Without STARTTLS under SMTP_REQUIRE_TLS, Mailer.open() reports it like an unreachable relay: nothing is sent,
    # the mails wait for the next run.
    return connect(config.SMTP_HOST, config.SMTP_PORT, config.SMTP_REQUIRE_TLS, timeout=30)


def _address_gone(code: int, message: bytes | str) -> bool:
    """Whether a refusal says the recipient's address does not exist (ADDRESS_GONE, e.g. 5.1.1 user
    unknown). Sender, relay and policy refusals say nothing about the address: they are never taken as
    "cannot be reached"."""
    text = message.decode(errors="replace") if isinstance(message, bytes) else message
    status = text.strip().split(" ", 1)[0] if text.strip() else ""
    return code >= 500 and status in ADDRESS_GONE


class Mailer:
    """One SMTP session for a step. Checks the session before each mail and reconnects when the relay
    closed it (e.g. a limit of messages per connection) or answers 421 before taking the message.

    A refusal (UNDELIVERABLE, REFUSED) is only recorded when the relay is `trusted`: it accepted our
    sender and a known address (probe at the first connection), or took another mail in the same run.
    If it refuses everyone, the sender or the relay is wrong, not the users' addresses.

    Once the relay cannot be reached, the step sends nothing more (each attempt would wait for the
    timeout); the mails are tried again on the next run."""

    def __init__(self, step: str, probe_to: str | None = None) -> None:
        self.step = step
        self.probe_to = probe_to
        self.smtp: smtplib.SMTP | None = None
        self.delivered = 0
        self.sender_ok = False
        self.probe_reply = ""
        self.down = False
        self._probed = False

    @property
    def trusted(self) -> bool:
        return self.sender_ok or self.delivered > 0

    def open(self) -> bool:
        if self.down:
            return False
        try:
            self.smtp = _smtp()
        except (OSError, smtplib.SMTPException) as e:
            print(f"ERROR {self.step}: SMTP {config.SMTP_HOST}:{config.SMTP_PORT}: {type(e).__name__}: {e}", flush=True)
            self.smtp = None
            self.down = True
            return False
        if not self._probed:
            self._probed = True
            self._probe(self.smtp)
        return True

    def _probe(self, smtp: smtplib.SMTP) -> None:
        """MAIL FROM our sender, RCPT TO the probe address, RSET (nothing is sent): sets sender_ok."""
        sender = parseaddr(config.MAIL_FROM)[1]
        probe = self.probe_to or report_addresses()[0]
        try:
            smtp.ehlo_or_helo_if_needed()  # SMTP_SSL (465) has not said hello yet; sendmail would
            code, reply = smtp.mail(sender)
            if code == 250:
                code, reply = smtp.rcpt(probe)
        except (OSError, smtplib.SMTPException) as e:
            code, reply = 0, str(e)
        # Separately: a relay that closes here must not hide its answer to MAIL FROM or RCPT TO.
        with contextlib.suppress(OSError, smtplib.SMTPException):
            smtp.rset()
        text = reply.decode(errors="replace") if isinstance(reply, bytes) else str(reply)
        self.sender_ok = code in (250, 251)
        self.probe_reply = f"{code} {text}".strip()

    def close(self) -> None:
        if self.smtp is not None:
            with contextlib.suppress(OSError, smtplib.SMTPException):
                self.smtp.quit()
            self.smtp = None

    def __enter__(self) -> "Mailer":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _outcome(self, error: Exception, what: str) -> str | None:
        """SENT is never returned here: UNDELIVERABLE, REFUSED, FAILED, or None when the relay answered 421
        before it took the message (worth a new connection)."""
        if isinstance(error, smtplib.SMTPRecipientsRefused):
            replies = list(error.recipients.values())
            if replies and all(_address_gone(code, msg) for code, msg in replies):
                print(f"{self.step}: {what}: address does not exist ({replies[0][0]})", flush=True)
                return UNDELIVERABLE
            if any(code == 421 for code, _ in replies):
                return None
            if replies and all(code >= 500 for code, _ in replies):
                print(f"ERROR {self.step}: {what}: refused for good: {_replies(replies)}", flush=True)
                return REFUSED
        elif isinstance(error, smtplib.SMTPServerDisconnected):
            # Mid-transfer: the relay may have taken the message, so it is not sent again now.
            print(f"ERROR {self.step}: {what}: the relay closed the connection during the transfer", flush=True)
            self.close()
            return FAILED
        elif isinstance(error, smtplib.SMTPResponseException) and error.smtp_code == 421:
            return None  # e.g. at MAIL FROM after the relay's limit of messages per connection
        elif (isinstance(error, smtplib.SMTPDataError) and error.smtp_code >= 500) or isinstance(
            error, smtplib.SMTPNotSupportedError
        ):
            # The message refused at DATA, or an address the relay cannot take (SMTPUTF8).
            print(f"ERROR {self.step}: {what}: refused for good: {type(error).__name__}: {_redact(error)}", flush=True)
            return REFUSED
        print(f"ERROR {self.step}: {what}: {type(error).__name__}: {_redact(error)}", flush=True)
        return FAILED

    def _ready(self) -> bool:
        """An open session: the current one if the relay still answers, otherwise a new one."""
        if self.smtp is not None:
            try:
                alive = self.smtp.noop()[0] == 250
            except (OSError, smtplib.SMTPException):
                alive = False
            if not alive:
                self.close()
        return self.smtp is not None or self.open()

    def send(self, mail: EmailMessage, what: str) -> str:
        """SENT, UNDELIVERABLE (the address does not exist), REFUSED (refused for good) or FAILED."""
        for _attempt in range(2):
            if not self._ready() or self.smtp is None:
                return FAILED
            try:
                self.smtp.send_message(mail, to_addrs=[a for _, a in getaddresses([str(mail["To"])]) if a])
            except (OSError, smtplib.SMTPException) as e:
                outcome = self._outcome(e, what)
                if outcome is not None:
                    return outcome
            else:
                self.delivered += 1
                return SENT
            print(f"{self.step}: the relay closed the session ({what}), reconnecting", flush=True)
            self.close()
        print(f"ERROR {self.step}: {what}: the relay closed the session again", flush=True)
        return FAILED


def report_addresses() -> list[str]:
    """BEBBI_BOT_GOVERNANCE_REPORT_TO (one or more addresses, comma-separated), or MAIL_FROM."""
    return [a for _, a in getaddresses([config.BEBBI_BOT_GOVERNANCE_REPORT_TO or config.MAIL_FROM]) if a] or [
        parseaddr(config.MAIL_FROM)[1]
    ]


def _replies(replies: Iterable[tuple[int, bytes | str]]) -> str:
    return "; ".join(
        f"{code} {_redact(msg.decode(errors='replace') if isinstance(msg, bytes) else msg)}" for code, msg in replies
    )


def check_relay(step: str) -> int:
    """For dry runs: connect to the relay and have it accept the sender and the report address (MAIL FROM,
    RCPT TO, then RSET: nothing is sent), so a wrong host or sender shows up before going live."""
    mailer = Mailer(step)
    if not mailer.open():
        return 1
    mailer.close()
    sender, probe = parseaddr(config.MAIL_FROM)[1], report_addresses()[0]
    if not mailer.sender_ok:
        print(
            f"ERROR {step}: SMTP {config.SMTP_HOST}:{config.SMTP_PORT} refuses {sender} -> {probe}: {mailer.probe_reply}",
            flush=True,
        )
        return 1
    print(
        f"{step}: SMTP {config.SMTP_HOST}:{config.SMTP_PORT} accepts {sender} -> {probe} (dry run, nothing sent)",
        flush=True,
    )
    return 0


def _record_refusals(step: str, mailer: Mailer, refusals: list[Callable[[], None]]) -> int:
    """Record the refusals of a run, but only if the relay is trusted (Mailer.trusted); returns 1 if not."""
    if refusals and not mailer.trusted:
        print(
            f"ERROR {step}: the relay refuses our sender ({mailer.probe_reply}) and took no mail in this run, so"
            f" {len(refusals)} refusal(s) are not recorded (check MAIL_FROM and the relay); tried again on the next run",
            flush=True,
        )
        return 1
    for record in refusals:
        record()
    return 0


class Recipient(NamedTuple):
    email: str
    name: str
    items: list[tuple[str, str, int | None]]  # (id, title or name, timestamp)
