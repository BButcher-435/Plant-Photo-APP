"""Transient error classification and ``retry_request`` (shared by every event consumer)."""

from __future__ import annotations

import pytest
from botocore.exceptions import ClientError, ConnectTimeoutError, EndpointConnectionError
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy.exc import IntegrityError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.core.config import OutboxSettings
from app.events import consumer
from app.events.consumer import (
    TRANSIENT_ERROR_REASON,
    TRANSIENT_ERRORS,
    is_transient,
    retry_request,
)
from app.modules.observations.verification import pipeline
from app.workers.runtime import RetryRequested

# What a database error text looks like: it quotes the statement's parameters.
_FAILED_STATEMENT = "UPDATE observations [parameters: ('38.6101', 'POINT(27.4512 38.6101)')]"


def _client_error(status: int, code: str) -> ClientError:
    return ClientError(
        {"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}, "GetObject"
    )


@pytest.mark.parametrize(
    ("error", "transient"),
    [
        (OperationalError("SELECT 1", {}, OSError("refused")), True),
        (InterfaceError("SELECT 1", {}, OSError("closed")), True),
        (PoolTimeoutError("pool exhausted"), True),
        (EndpointConnectionError(endpoint_url="http://s3"), True),
        (ConnectTimeoutError(endpoint_url="http://s3"), True),
        (RedisConnectionError("down"), True),
        (RedisTimeoutError("slow"), True),
        (ConnectionResetError("reset"), True),
        (TimeoutError(), True),
        (_client_error(500, "InternalError"), True),
        (_client_error(503, "ServiceUnavailable"), True),
        (_client_error(400, "SlowDown"), True),
        (_client_error(400, "RequestTimeout"), True),
        (_client_error(403, "AccessDenied"), False),
        (_client_error(404, "NoSuchKey"), False),
        (ResponseError("WRONGTYPE"), False),
        (IntegrityError("INSERT", {}, Exception("duplicate")), False),
        (ValueError("bug"), False),
        (KeyError("bug"), False),
    ],
)
def test_transient_infrastructure_errors_are_recognised(
    error: BaseException, transient: bool
) -> None:
    assert is_transient(error) is transient


def test_the_verification_pipeline_uses_the_shared_classification() -> None:
    assert pipeline.is_transient is consumer.is_transient
    assert not hasattr(pipeline, "TRANSIENT_ERRORS")
    assert OperationalError in TRANSIENT_ERRORS
    assert RedisConnectionError in TRANSIENT_ERRORS


def test_retry_request_waits_the_outbox_base_delay_and_names_only_the_class() -> None:
    settings = OutboxSettings(retry_base_seconds=7.5, retry_max_seconds=60)
    error = OperationalError(_FAILED_STATEMENT, {}, OSError("x"))

    request = retry_request(error, settings=settings)

    assert isinstance(request, RetryRequested)
    assert request.countdown == 7.5
    assert request.reason == f"OperationalError: {TRANSIENT_ERROR_REASON}"
    assert request.reason == "OperationalError: transient infrastructure error"
    assert "38.6101" not in request.reason
    assert str(request) == request.reason


def test_retry_request_uses_the_default_outbox_delay() -> None:
    request = retry_request(RedisConnectionError("down"), settings=OutboxSettings())

    assert request.countdown == OutboxSettings().retry_base_seconds
    assert request.reason == "ConnectionError: transient infrastructure error"
