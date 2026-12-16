"""Operational commands: ``python -m app.cli <command>``.

``bootstrap-storage`` creates the object storage buckets, applies the
public-read policy to the public bucket and removes any policy from the
originals bucket (re-asserting that originals stay private); the docker
compose init service runs it once before the API starts. It retries while the
storage service is still starting and exits non-zero if the buckets could not
be prepared.

``outbox-requeue --dead [--event-type TYPE]`` resets ``dead`` outbox rows
(events whose publishing exhausted its retries) to ``pending`` with zero
attempts, so the relay publishes them again on its next run. Idempotent;
logs the number of rows reset; exit code 0 on success, 1 on a database
error.

Account administration (the account is found by its e-mail address, which
is normalised like at registration):

* ``grant-role --email E --role user|expert|moderator`` sets the role. A
  change bumps the account's ``token_version`` and revokes its refresh tokens
  (the user logs in again with the new role) and invalidates the cached auth
  state. Granting ``expert`` to an account without specialties logs a
  warning: such an expert only sees uncategorised observations.
* ``grant-specialty --email E --category CODE`` lets the account review a
  taxon category (warns when the account is not an expert yet);
  ``revoke-specialty --email E --category CODE`` takes it back.

They are idempotent (repeating one changes nothing and succeeds). Exit codes:
0 success (also when nothing had to change), 1 database or Redis error,
2 usage error, 3 unknown account or category.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from collections.abc import Callable, Sequence

import structlog
from botocore.exceptions import BotoCoreError, ClientError
from tenacity import AsyncRetrying, retry_if_exception_type, stop_after_attempt, wait_fixed

from app.core.config import Settings, get_settings
from app.core.db import Database
from app.core.enums import UserRole
from app.core.logging import configure_logging
from app.core.redis import RedisManager
from app.core.storage import ObjectStorage
from app.events.outbox import requeue_dead_events
from app.modules.auth import service as auth_service

logger = structlog.get_logger(__name__)

EXIT_OK = 0
EXIT_FAILURE = 1
# argparse exits with 2 on usage errors.
EXIT_NOT_FOUND = 3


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


async def outbox_requeue(settings: Settings, *, event_type: str | None) -> int:
    database = Database()
    database.init(settings.database, application_name="circuif-cli", null_pool=True)
    try:
        async with database.session() as session:
            count = await requeue_dead_events(session, event_type=event_type)
            await session.commit()
    except Exception:
        logger.exception("outbox_requeue_failed")
        return 1
    finally:
        await database.dispose()
    logger.info("outbox_requeue_completed", requeued=count, event_type=event_type)
    return 0


def _run_outbox_requeue(args: argparse.Namespace, settings: Settings) -> int:
    return asyncio.run(outbox_requeue(settings, event_type=args.event_type))


def _cli_database(settings: Settings) -> Database:
    database = Database()
    database.init(settings.database, application_name="circuif-cli", null_pool=True)
    return database


async def _invalidate_auth_state(settings: Settings, user_id: uuid.UUID) -> None:
    redis = RedisManager()
    redis.init(settings.redis)
    try:
        cache = auth_service.AuthStateCache(
            redis.client,
            key_prefix=redis.key_prefix,
            ttl_seconds=settings.security.auth_state_cache_seconds,
        )
        await cache.invalidate(user_id)
    finally:
        await redis.close()


async def grant_role(settings: Settings, *, email: str, role: UserRole) -> int:
    database = _cli_database(settings)
    try:
        async with database.session() as session:
            user = await auth_service.find_user_by_email(session, email)
            if user is None:
                logger.error("account_not_found", command="grant-role")
                return EXIT_NOT_FOUND
            changed = await auth_service.set_role(session, user.id, role)
            specialties = await auth_service.get_expert_specialties(session, user.id)
            await session.commit()
    except Exception:
        logger.exception("grant_role_failed")
        return EXIT_FAILURE
    finally:
        await database.dispose()
    if changed:
        try:
            await _invalidate_auth_state(settings, user.id)
        except Exception:
            logger.exception(
                "auth_state_invalidation_failed",
                user_id=str(user.id),
                consequence="the change applies once the cached state expires",
            )
            return EXIT_FAILURE
    logger.info(
        "role_granted" if changed else "role_unchanged", user_id=str(user.id), role=role.value
    )
    if role is UserRole.EXPERT and not specialties:
        logger.warning(
            "expert_without_specialty",
            user_id=str(user.id),
            consequence="the expert only sees uncategorised observations; use grant-specialty",
        )
    return EXIT_OK


async def change_specialty(settings: Settings, *, email: str, category: str, grant: bool) -> int:
    command = "grant-specialty" if grant else "revoke-specialty"
    database = _cli_database(settings)
    try:
        async with database.session() as session:
            user = await auth_service.find_user_by_email(session, email)
            if user is None:
                logger.error("account_not_found", command=command)
                return EXIT_NOT_FOUND
            if grant:
                changed = await auth_service.grant_specialty(session, user.id, category)
            else:
                changed = await auth_service.revoke_specialty(session, user.id, category)
            await session.commit()
    except auth_service.UnknownCategoryError:
        logger.error("category_not_found", command=command, category=category)
        return EXIT_NOT_FOUND
    except Exception:
        logger.exception("specialty_change_failed", command=command)
        return EXIT_FAILURE
    finally:
        await database.dispose()
    if grant:
        event = "specialty_granted" if changed else "specialty_already_granted"
    else:
        event = "specialty_revoked" if changed else "specialty_not_held"
    logger.info(event, user_id=str(user.id), category=category)
    if grant and user.role is not UserRole.EXPERT:
        logger.warning(
            "specialty_without_expert_role",
            user_id=str(user.id),
            consequence="specialties take effect once the account has the expert role",
        )
    return EXIT_OK


def _run_grant_role(args: argparse.Namespace, settings: Settings) -> int:
    return asyncio.run(grant_role(settings, email=args.email, role=args.role))


def _run_grant_specialty(args: argparse.Namespace, settings: Settings) -> int:
    return asyncio.run(
        change_specialty(settings, email=args.email, category=args.category, grant=True)
    )


def _run_revoke_specialty(args: argparse.Namespace, settings: Settings) -> int:
    return asyncio.run(
        change_specialty(settings, email=args.email, category=args.category, grant=False)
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
    requeue = commands.add_parser(
        "outbox-requeue", help="reset dead outbox events to pending so they are published again"
    )
    requeue.add_argument(
        "--dead",
        action="store_true",
        required=True,
        help="requeue events marked dead (the only supported selection)",
    )
    requeue.add_argument(
        "--event-type", help="only events of this type, e.g. observation.submitted"
    )
    requeue.set_defaults(handler=_run_outbox_requeue)
    role = commands.add_parser(
        "grant-role", help="set an account's role (its sessions end; idempotent)"
    )
    role.add_argument("--email", required=True, help="e-mail address of the account")
    role.add_argument(
        "--role",
        required=True,
        type=UserRole,
        choices=list(UserRole),
        help="the new role",
    )
    role.set_defaults(handler=_run_grant_role)
    for name, handler, verb in (
        ("grant-specialty", _run_grant_specialty, "let an account review"),
        ("revoke-specialty", _run_revoke_specialty, "stop an account reviewing"),
    ):
        specialty = commands.add_parser(name, help=f"{verb} a taxon category (idempotent)")
        specialty.add_argument("--email", required=True, help="e-mail address of the account")
        specialty.add_argument("--category", required=True, help="taxon category code, e.g. flower")
        specialty.set_defaults(handler=handler)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    settings = get_settings()
    configure_logging(settings)
    handler: Callable[[argparse.Namespace, Settings], int] = args.handler
    return handler(args, settings)


if __name__ == "__main__":
    sys.exit(main())
