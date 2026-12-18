"""The Phase 4 router objects: prefixes, tags and their mount in the versioned API."""

from __future__ import annotations

import pytest
from fastapi import APIRouter

from app.api import router as api
from app.modules.messages.router import router as messages_router
from app.modules.settings.admin_router import admin_router as support_admin_router
from app.modules.settings.help_router import router as help_router
from app.modules.settings.router import router as settings_router
from app.modules.social.admin_router import admin_router as moderation_admin_router
from app.modules.social.report_router import router as report_router
from app.modules.social.router import router as social_router


@pytest.mark.parametrize(
    ("router", "prefix", "tags", "name"),
    [
        (social_router, "", ["social"], "social_router"),
        (report_router, "", ["reports"], "report_router"),
        (moderation_admin_router, "/admin", ["moderation admin"], "moderation_admin_router"),
        (messages_router, "/messages", ["messages"], "messages_router"),
        (settings_router, "", ["settings"], "settings_router"),
        (help_router, "", ["help"], "help_router"),
        (support_admin_router, "/admin", ["support admin"], "support_admin_router"),
    ],
)
def test_router_objects_carry_their_prefix_and_tags(
    router: APIRouter, prefix: str, tags: list[str], name: str
) -> None:
    assert router.prefix == prefix
    assert router.tags == tags
    assert getattr(api, name) is router
