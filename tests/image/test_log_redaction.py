"""Tests for the log redaction hook (log_redaction.py): the original name of an upload leaves the log record, the
file id stays.

The records go through real loguru (0.7.3, as in the image) and through copies of upstream's ``InterceptHandler`` and
``_json_sink`` (utils/logger.py at v0.13.5, without the OpenTelemetry branches), because the deployment logs JSON.
"""

import json
import logging
import sys
import traceback
import types

import pytest
from loguru._logger import Core, Logger

import log_redaction as hook

FILE_ID = "0b7a2f0e-58a3-4c1c-9d6e-3f2a1b4c5d6e"
OTHER_ID = "9c1d2e3f-0a1b-4c2d-8e3f-4a5b6c7d8e9f"
NAME = "Lebenslauf Hans Muster (2026).final.pdf"
LOCAL = f"/app/backend/owui-data/uploads/{FILE_ID}_{NAME}"


def make_logger_module(log_format: str = "json") -> types.ModuleType:
    """Shaped like open_webui.utils.logger: a loguru ``logger``, ``_json_sink``, ``InterceptHandler``, ``start_logger``."""
    logger = Logger(
        core=Core(),
        exception=None,
        depth=0,
        record=False,
        lazy=False,
        colors=False,
        raw=False,
        capture=True,
        patchers=[],
        extra={},
    )

    def stdout_format(record) -> str:
        return "{level: <8} | {name}:{function}:{line} - {message}\n{exception}"

    def _json_sink(message) -> None:
        record = message.record
        log_entry = {
            "ts": record["time"].isoformat(timespec="milliseconds"),
            "level": record["level"].name.lower(),
            "msg": record["message"],
            "caller": f"{record['name']}:{record['function']}:{record['line']}",
        }
        if record["extra"]:
            log_entry["extra"] = record["extra"]
        exc = record["exception"]
        if exc is not None:
            log_entry["error"] = {
                "type": exc.type.__name__ if exc.type else None,
                "message": str(exc.value) if exc.value else None,
                "stacktrace": "".join(traceback.format_exception(exc.type, exc.value, exc.traceback)).rstrip(),
            }
        sys.stdout.write(json.dumps(log_entry, ensure_ascii=False, default=str) + "\n")
        sys.stdout.flush()

    class InterceptHandler(logging.Handler):
        def emit(self, record):
            try:
                level = logger.level(record.levelname).name
            except ValueError:
                level = record.levelno
            frame, depth = sys._getframe(6), 6
            while frame and frame.f_code.co_filename == logging.__file__:
                frame = frame.f_back
                depth += 1
            message = record.getMessage()
            logger.opt(depth=depth, exception=record.exc_info).log(level, message)

    def start_logger() -> None:
        logger.remove()
        if log_format == "json":
            logger.add(_json_sink, level="INFO", diagnose=False)
        else:
            # Upstream adds sys.stdout itself; here a function, so the write reaches the stdout pytest captures.
            # diagnose=LOGURU_DIAGNOSE upstream, False unless set: True prints the values of local variables.
            logger.add(lambda message: sys.stdout.write(message), level="INFO", format=stdout_format, diagnose=False)

    module = types.ModuleType("open_webui.utils.logger")
    module.logger = logger  # ty: ignore[unresolved-attribute]
    module._json_sink = _json_sink  # ty: ignore[unresolved-attribute]
    module.InterceptHandler = InterceptHandler  # ty: ignore[unresolved-attribute]
    module.start_logger = start_logger  # ty: ignore[unresolved-attribute]
    return module


@pytest.fixture
def upstream_log(request):
    """A standard-library logger as Open WebUI's modules use it, routed into loguru with the hook installed."""
    module = make_logger_module(getattr(request, "param", "json"))
    hook.install_log_redaction_hook(module)
    module.start_logger()  # after the hook, as in main.py: start_logger() must not drop the patcher
    log = logging.getLogger(f"open_webui.test_{id(module)}")
    log.propagate = False
    log.setLevel(logging.INFO)
    log.addHandler(module.InterceptHandler())
    return log


def entries(capsys) -> list[dict]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


# ── redact ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        # storage/provider.py LocalStorageProvider.delete_file
        (
            f"File {LOCAL} not found in local storage.",
            f"File /app/backend/owui-data/uploads/{FILE_ID}_[file name removed]",
        ),
        # retrieval/loaders/main.py DoclingLoader, logged by routers/retrieval.py
        (
            f"Error calling Docling: conversion status skipped - File format not allowed: {FILE_ID}_{NAME}",
            f"Error calling Docling: conversion status skipped - File format not allowed: {FILE_ID}_[file name removed]",
        ),
        (
            f"Error deleting s3://bebbi/uploads/{FILE_ID}_{NAME}",
            f"Error deleting s3://bebbi/uploads/{FILE_ID}_[file name removed]",
        ),
        (f"{FILE_ID.upper()}_Zeugnis.PDF", f"{FILE_ID.upper()}_[file name removed]"),
        # An OSError quotes the path; the quote is part of what may be a name.
        (
            f"[Errno 36] File name too long: '{LOCAL}'",
            f"[Errno 36] File name too long: '/app/backend/owui-data/uploads/{FILE_ID}_[file name removed]",
        ),
    ],
)
def test_the_name_after_the_file_id_is_removed_and_the_id_stays(line, expected):
    assert hook.redact(line) == expected


def test_every_file_id_of_a_line_stays():
    line = f"deleted {FILE_ID}_Zeugnis Anna.pdf, uploads/{OTHER_ID}_Protokoll 12.03.2026.docx and more"
    assert hook.redact(line) == f"deleted {FILE_ID}_[file name removed] {OTHER_ID}_[file name removed]"


def test_only_the_line_with_the_name_is_cut():
    text = f"first line\n  File {LOCAL} not found\nlast line {OTHER_ID}"
    assert hook.redact(text) == (
        f"first line\n  File /app/backend/owui-data/uploads/{FILE_ID}_[file name removed]\nlast line {OTHER_ID}"
    )


@pytest.mark.parametrize(
    "line",
    [
        "",
        "GLOBAL_LOG_LEVEL: INFO",
        f"Error processing file: {FILE_ID}",
        f"collection file-{FILE_ID} has 12 chunks",
        f"User {FILE_ID} joining document {OTHER_ID}",
        "tool_call_id call_0b7a2f0e_58a3 failed",
    ],
)
def test_text_without_an_upload_name_is_returned_as_it_is(line):
    assert hook.redact(line) is line


# ── through loguru, JSON as in the deployment ───────────────────────────────


def test_the_delete_warning_keeps_id_level_and_caller(upstream_log, capsys):
    upstream_log.warning(f"File {LOCAL} not found in local storage.")
    upstream_log.info("Linked file %s to knowledge %s", FILE_ID, "kb1")
    first, second = entries(capsys)
    assert first["msg"] == f"File /app/backend/owui-data/uploads/{FILE_ID}_[file name removed]"
    assert first["level"] == "warning"
    assert first["caller"].endswith(
        ":test_the_delete_warning_keeps_id_level_and_caller:" + first["caller"].split(":")[-1]
    )
    assert "error" not in first
    assert second["msg"] == f"Linked file {FILE_ID} to knowledge kb1"


def missing_local_copy():
    raise FileNotFoundError(2, "No such file or directory", LOCAL)


def convert():
    """What routers/retrieval.py logs with log.exception(e): the loader's error, raised while handling another one."""
    try:
        missing_local_copy()
    except FileNotFoundError as e:
        # A plain Exception, as retrieval/loaders/main.py raises it.
        raise Exception(f"Error calling Docling: File format not allowed: {FILE_ID}_{NAME}") from e  # noqa: TRY002


def name_too_long():
    raise OSError(36, "File name too long", LOCAL)


def store(*, suppress_context: bool):
    try:
        name_too_long()
    except OSError:
        if suppress_context:
            raise RuntimeError(f"could not store {FILE_ID}_{NAME}") from None
        raise RuntimeError("upload failed")  # noqa: B904


def caught(function, **kwargs) -> Exception:
    try:
        function(**kwargs)
    except Exception as e:
        return e
    raise AssertionError(f"{function.__name__} did not raise")


def test_a_logged_exception_loses_the_name_in_message_and_traceback(upstream_log, capsys):
    try:
        convert()
    except Exception as e:
        error = e
        upstream_log.exception(e)
    (entry,) = entries(capsys)
    raw = json.dumps(entry, ensure_ascii=False)
    assert "Lebenslauf" not in raw and "Muster" not in raw
    assert entry["msg"] == f"Error calling Docling: File format not allowed: {FILE_ID}_[file name removed]"
    assert entry["error"]["type"] == "Exception"
    assert entry["error"]["message"] == entry["msg"]
    stack = entry["error"]["stacktrace"]
    assert stack.startswith("Traceback (most recent call last):")
    assert "FileNotFoundError: [Errno 2] No such file or directory: '/app/backend/owui-data/uploads/" in stack
    assert "The above exception was the direct cause of the following exception:" in stack
    assert stack.count(f"{FILE_ID}_[file name removed]") == 2
    assert "in missing_local_copy" in stack and "in convert" in stack  # the frames are the original ones
    # The exception itself is what the user sees on the failed upload: unchanged.
    assert str(error) == f"Error calling Docling: File format not allowed: {FILE_ID}_{NAME}"
    assert NAME in str(error.__cause__)


def test_an_exception_without_upload_names_is_logged_as_the_same_object(upstream_log, capsys):
    def save():
        raise ValueError("Error saving document to vector database")

    error = caught(save)
    assert hook.redacted_exception(error) is error
    try:
        save()
    except ValueError:
        upstream_log.exception("process_file failed for %s", FILE_ID)
    (entry,) = entries(capsys)
    assert entry["msg"] == f"process_file failed for {FILE_ID}"
    assert entry["error"]["type"] == "ValueError"
    assert entry["error"]["stacktrace"].endswith("ValueError: Error saving document to vector database")


@pytest.mark.parametrize("upstream_log", ["text"], indirect=True)
def test_the_text_format_is_covered_too(upstream_log, capsys):
    try:
        convert()
    except Exception as e:
        upstream_log.exception(e)
    out = capsys.readouterr().out
    assert "Lebenslauf" not in out and "Muster" not in out
    assert out.count(f"{FILE_ID}_[file name removed]") == 3  # message, cause, logged exception
    assert "FileNotFoundError: " in out and "\nException: Error calling Docling" in out


def test_a_name_in_the_context_of_the_logged_exception_is_removed():
    error = caught(store, suppress_context=False)
    clean = hook.redacted_exception(error)
    assert clean is not error
    assert NAME in str(error.__context__)
    printed = "".join(traceback.format_exception(clean))
    assert "Lebenslauf" not in printed
    assert "During handling of the above exception, another exception occurred:" in printed
    assert printed.rstrip().endswith("RuntimeError: upload failed")
    assert (
        f"OSError: [Errno 36] File name too long: '/app/backend/owui-data/uploads/{FILE_ID}_[file name removed]"
        in printed
    )


def test_suppressed_context_stays_suppressed():
    error = caught(store, suppress_context=True)
    printed = "".join(traceback.format_exception(hook.redacted_exception(error)))
    assert "OSError" not in printed and "Lebenslauf" not in printed
    assert printed.rstrip().endswith(f"RuntimeError: could not store {FILE_ID}_[file name removed]")


def test_exception_groups_and_notes_are_covered():
    plain = ValueError("unrelated")
    named = FileNotFoundError(2, "No such file or directory", LOCAL)
    group = ExceptionGroup(f"loading {FILE_ID}_{NAME}", [plain, named])
    group.add_note(f"while indexing {OTHER_ID}_Zeugnis.pdf")
    clean = hook.redacted_exception(group)
    printed = "".join(traceback.format_exception(clean))
    assert "Lebenslauf" not in printed and "Zeugnis" not in printed
    assert f"loading {FILE_ID}_[file name removed] (2 sub-exceptions)" in printed
    assert f"while indexing {OTHER_ID}_[file name removed]" in printed
    assert clean.exceptions[0] is plain
    assert group.message.endswith(NAME) and group.__notes__ == [f"while indexing {OTHER_ID}_Zeugnis.pdf"]


def test_a_module_qualified_exception_keeps_its_printed_name():
    class UploadRefused(Exception):
        pass

    printed = "".join(traceback.format_exception(hook.redacted_exception(UploadRefused(f"{FILE_ID}_{NAME}"))))
    expected = f"{UploadRefused.__module__}.{UploadRefused.__qualname__}: {FILE_ID}_[file name removed]"
    assert printed.rstrip() == expected


# ── the patcher never breaks a log call ─────────────────────────────────────


def test_a_record_the_patcher_cannot_read_is_left_alone_and_reported_once(monkeypatch, caplog):
    monkeypatch.setattr(hook, "_failed", False)

    class Unprintable(Exception):
        def __str__(self):
            raise RuntimeError("no text")

    record = {"message": "upload failed", "exception": types.SimpleNamespace(value=Unprintable())}
    with caplog.at_level(logging.ERROR, logger="log_redaction"):
        hook.patch_record(record)
        hook.patch_record(record)
        hook.patch_record({})
    assert record["message"] == "upload failed"
    assert [r.getMessage() for r in caplog.records] == [
        "[LogRedaction] Could not check a log record for upload file names; further failures are not logged"
    ]


def test_records_without_exception_or_with_an_empty_one_pass():
    for exception in (None, types.SimpleNamespace(type=None, value=None, traceback=None)):
        record = {"message": f"{FILE_ID}_{NAME}", "exception": exception}
        hook.patch_record(record)
        assert record == {"message": f"{FILE_ID}_[file name removed]", "exception": exception}


# ── install ─────────────────────────────────────────────────────────────────


def test_install_sets_the_patcher_on_open_webuis_logger():
    module = make_logger_module()
    hook.install_log_redaction_hook(module)
    assert module.logger._core.patcher is hook.patch_record


@pytest.mark.parametrize("missing", ["logger", "start_logger"])
def test_install_fails_when_open_webui_logs_differently(missing):
    module = make_logger_module()
    delattr(module, missing)
    with pytest.raises(RuntimeError, match="check how Open WebUI logs"):
        hook.install_log_redaction_hook(module)
