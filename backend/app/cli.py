"""Operational commands: ``python -m app.cli <command>``.

``bootstrap-storage`` creates the object storage buckets, applies the
public-read policy to the public bucket and removes any policy from the
originals bucket (re-asserting that originals stay private); the docker
compose init service runs it once before the API starts. It retries while the
storage service is still starting and exits non-zero if the buckets could not
be prepared.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable, Sequence

import structlog
from botocore.exceptions import BotoCoreError, ClientError
from tenacity import AsyncRetrying, retry_if_exception_type, stop_after_attempt, wait_fixed

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.core.storage import ObjectStorage

logger = structlog.get_logger(__name__)


async def bootstrap_storage(settings: Settings, *, attempts: int, delay_seconds: float) -> int:
    storage = ObjectStorage()
    await storage.init(settings.storage)
    try:
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(attempts),
            wait=wait_fixed(delay_seconds),
            retry=retry_if_exception_type((BotoCoreError, ClientError, OSError)),
            reraise=True,
        ):
            with attempt:
                if attempt.retry_state.attempt_number > 1:
                    logger.info(
                        "storage_bootstrap_retry", attempt=attempt.retry_state.attempt_number
                    )
                await storage.ensure_buckets()
    except Exception:
        logger.exception("storage_bootstrap_failed", endpoint=settings.storage.endpoint_url)
        return 1
    finally:
        await storage.close()
    logger.info(
        "storage_bootstrap_completed",
        buckets=[settings.storage.originals_bucket, settings.storage.public_bucket],
    )
    return 0


def _run_bootstrap_storage(args: argparse.Namespace, settings: Settings) -> int:
    return asyncio.run(
        bootstrap_storage(settings, attempts=max(1, args.attempts), delay_seconds=args.delay)
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    storage = commands.add_parser(
        "bootstrap-storage", help="create buckets and (re)apply their access policies"
    )
    storage.add_argument("--attempts", type=int, default=30, help="connection attempts")
    storage.add_argument("--delay", type=float, default=2.0, help="seconds between attempts")
    storage.set_defaults(handler=_run_bootstrap_storage)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings)
    handler: Callable[[argparse.Namespace, Settings], int] = args.handler
    return handler(args, settings)


if __name__ == "__main__":
    sys.exit(main())
