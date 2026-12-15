"""structlog configuration: JSON output, stdlib integration, context variables,
redaction of database error text."""

from __future__ import annotations

import json
import logging
import traceback
from collections.abc import Callable, Iterator

import asyncpg
import pytest
import structlog
from sqlalchemy.dialects.postgresql.asyncpg import AsyncAdapt_asyncpg_dbapi
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.core.logging import (
    REDACTED,
    configure_logging,
    get_request_id,
    redact_sensitive_text,
)

# Raw observation point of the synthetic error below, as it appears in the
# bound parameters (EWKT) and in PostgreSQL's failing row (EWKB hex).
RAW_LATITUDE, RAW_LONGITUDE = "38.612345", "27.430987"
RAW_POINT_EWKB = "0101000020E61000004B00FE29556E3B403F6F2A52614E4340"
CONSTRAINT = "ck_observations_public_location_matches_visibility"


@pytest.fixture
def enable_json_logging(settings: Settings) -> Iterator[Callable[..., None]]:
    """Configure JSON logging from inside the test body.

    pytest swaps ``sys.stdout`` per test phase, and the handler binds the
    stream current at configuration time, so configuring during fixture setup
    would write past ``capsys``.
    """

    def enable(*, log_json: bool = True) -> None:
        configure_logging(settings.model_copy(update={"log_json": log_json, "log_level": "INFO"}))

    structlog.contextvars.clear_contextvars()
    yield enable
    structlog.contextvars.clear_contextvars()
    root = logging.getLogger()
    for handler in list(root.handlers):
        if handler.get_name() == "circuif":
            root.removeHandler(handler)


def _records(output: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in output.splitlines() if line.startswith("{")]


def test_structlog_events_are_json_with_context(
    enable_json_logging: Callable[[], None], capsys: pytest.CaptureFixture[str]
) -> None:
    enable_json_logging()
    structlog.contextvars.bind_contextvars(request_id="req-123")
    structlog.get_logger("circuif.tests").info("observation_submitted", species="Quercus")

    records = _records(capsys.readouterr().out)
    (record,) = [r for r in records if r["event"] == "observation_submitted"]
    assert record["species"] == "Quercus"
    assert record["request_id"] == "req-123"
    assert record["level"] == "info"
    assert record["logger"] == "circuif.tests"
    assert str(record["timestamp"]).endswith("Z")
    assert get_request_id() == "req-123"


def test_stdlib_records_share_the_format(
    enable_json_logging: Callable[[], None], capsys: pytest.CaptureFixture[str]
) -> None:
    enable_json_logging()
    structlog.contextvars.bind_contextvars(request_id="req-456")
    logging.getLogger("thirdparty.lib").warning("disk %s is %d%% full", "/data", 91)

    (record,) = [r for r in _records(capsys.readouterr().out) if r["logger"] == "thirdparty.lib"]
    assert record["event"] == "disk /data is 91% full"
    assert record["level"] == "warning"
    assert record["request_id"] == "req-456"


def test_exceptions_are_rendered(
    enable_json_logging: Callable[[], None], capsys: pytest.CaptureFixture[str]
) -> None:
    enable_json_logging()
    try:
        raise ValueError("broken")
    except ValueError:
        structlog.get_logger("circuif.tests").exception("task_failed")

    (record,) = [r for r in _records(capsys.readouterr().out) if r["event"] == "task_failed"]
    assert "ValueError: broken" in str(record["exception"])


def test_level_filtering(
    enable_json_logging: Callable[[], None], capsys: pytest.CaptureFixture[str]
) -> None:
    enable_json_logging()
    structlog.get_logger("circuif.tests").debug("too_verbose")

    assert not [r for r in _records(capsys.readouterr().out) if r["event"] == "too_verbose"]


def test_server_duplicate_of_handled_exception_is_dropped(
    enable_json_logging: Callable[[], None], capsys: pytest.CaptureFixture[str]
) -> None:
    enable_json_logging()
    server_logger = logging.getLogger("uvicorn.error")
    server_logger.error("Exception in ASGI application\n")
    server_logger.error("Server failure")

    events = [r["event"] for r in _records(capsys.readouterr().out)]
    assert "Server failure" in events
    assert not any(str(event).startswith("Exception in ASGI") for event in events)


def test_reconfiguration_keeps_a_single_handler(
    enable_json_logging: Callable[[], None], settings: Settings
) -> None:
    enable_json_logging()
    configure_logging(settings.model_copy(update={"log_json": True}))

    ours = [h for h in logging.getLogger().handlers if h.get_name() == "circuif"]
    assert len(ours) == 1
    assert logging.getLogger("uvicorn.access").propagate is False


def _database_error() -> IntegrityError:
    """An IntegrityError shaped like the one an engine without the privacy
    settings of ``app.core.db`` raises: bound parameters in its message, and
    the asyncpg error with PostgreSQL's DETAIL/HINT as the chained cause."""
    message = f'new row for relation "observations" violates check constraint "{CONSTRAINT}"'
    driver_error = asyncpg.exceptions.CheckViolationError(message)
    driver_error.detail = (
        f"Failing row contains (0196f0c3-2d1a-7c3e-8d4f-1a2b3c4d5e6f, {RAW_POINT_EWKB}, 74,\n"
        "Spil eteklerinde\n\nbol anemon, hidden)."
    )
    driver_error.hint = f'"SRID=4326;POINT({RAW_LONGITUDE} {RAW_LATITUDE}" <-- parse error'
    try:
        try:
            try:
                raise driver_error
            except asyncpg.PostgresError as cause:
                raise AsyncAdapt_asyncpg_dbapi.IntegrityError(message, cause) from cause
        except AsyncAdapt_asyncpg_dbapi.IntegrityError as dbapi_error:
            raise IntegrityError(
                "INSERT INTO observations (raw_location) VALUES (ST_GeomFromEWKT($1))",
                {"raw_location": f"SRID=4326;POINT({RAW_LONGITUDE} {RAW_LATITUDE})"},
                dbapi_error,
            ) from dbapi_error
    except IntegrityError as error:
        return error


def _assert_no_raw_location(text: str) -> None:
    assert RAW_LATITUDE not in text
    assert RAW_LONGITUDE not in text
    assert RAW_POINT_EWKB not in text
    assert "Failing row contains" not in text
    assert "eteklerinde" not in text


def test_redaction_removes_parameters_and_postgres_fields() -> None:
    error = _database_error()
    rendered = "".join(traceback.format_exception(error))
    # The input really carries the point, in both places.
    assert RAW_LATITUDE in str(error)
    assert "Failing row contains" in rendered

    text = redact_sensitive_text(rendered)

    _assert_no_raw_location(text)
    assert f"[parameters: {REDACTED}]" in text
    assert f"DETAIL:  {REDACTED}" in text
    assert f"HINT:  {REDACTED}" in text
    # What is needed for diagnosis stays: error classes, constraint, statement.
    assert "asyncpg.exceptions.CheckViolationError" in text
    assert CONSTRAINT in text
    assert "[SQL: INSERT INTO observations" in text


def test_redaction_without_a_known_end_removes_the_rest_of_the_text() -> None:
    # DETAIL directly followed by other text (e.g. a message embedding the
    # driver error): the end of the row cannot be told apart from the text
    # after it, so everything after DETAIL goes.
    text = redact_sensitive_text(
        f"(CheckViolationError) violates {CONSTRAINT}\n"
        f"DETAIL:  Failing row contains ({RAW_POINT_EWKB}).\n[SQL: INSERT ...]"
    )

    assert text == f"(CheckViolationError) violates {CONSTRAINT}\nDETAIL:  {REDACTED}"


def test_redaction_keeps_the_rest_of_a_chained_traceback() -> None:
    traceback_text = (
        "asyncpg.exceptions.UniqueViolationError: duplicate key value\n"
        "DETAIL:  Key (email)=(ayse@example.com) already exists.\n"
        "HINT:  quoted input\n\n"
        "The above exception was the direct cause of the following exception:\n\n"
        "Traceback (most recent call last):\n"
        '  File "service.py", line 12, in register\n'
        "sqlalchemy.exc.IntegrityError: duplicate key value"
    )

    text = redact_sensitive_text(traceback_text)

    assert "ayse@example.com" not in text
    assert "quoted input" not in text
    assert f"DETAIL:  {REDACTED}\nHINT:  {REDACTED}\n\nThe above exception" in text
    assert 'File "service.py", line 12, in register' in text


def test_redaction_of_driver_argument_errors() -> None:
    text = redact_sensitive_text(
        "invalid input for query argument $12: 'SRID=4326;POINT(27.430987 38.6123... "
        "(expected str, got float)"
    )

    assert text == f"invalid input for query argument $12: {REDACTED}"


def test_text_without_markers_is_unchanged() -> None:
    text = "Observation 42 verified (score 0.93) at POINT(27.4 38.6)"

    assert redact_sensitive_text(text) is text


@pytest.mark.parametrize("log_json", [True, False], ids=["json", "console"])
def test_database_errors_are_redacted_in_every_record(
    enable_json_logging: Callable[..., None],
    capsys: pytest.CaptureFixture[str],
    log_json: bool,
) -> None:
    enable_json_logging(log_json=log_json)
    error = _database_error()

    structlog.get_logger("circuif.tests").error("unhandled_exception", exc_info=error)
    structlog.get_logger("circuif.tests").warning("retrying", error=error)
    # Celery logs task failures as stdlib records, with the exception both in
    # the message and as exc_info.
    logging.getLogger("celery.app.trace").error(
        "Task %s raised unexpected: %s", "observations.verify", error, exc_info=error
    )

    output = capsys.readouterr().out
    _assert_no_raw_location(output)
    assert "unhandled_exception" in output
    assert "retrying" in output
    assert "raised unexpected" in output
    assert output.count(CONSTRAINT) >= 3
