"""The content moderation pipeline is built once by the application lifespan;
a rule that cannot be loaded aborts the start-up instead of failing requests."""

from __future__ import annotations

import pytest
from asgi_lifespan import LifespanManager

from app.core.config import Settings
from app.core.moderation import ContentModerationPipeline
from app.core.plugins import PluginLoadError
from app.main import create_app
from tests.factories.moderation import REJECT_ALL_TEXT, REVIEW_ALL_IMAGES, with_moderation

pytestmark = pytest.mark.usefixtures("clean_database", "flush_redis")


async def test_the_lifespan_builds_the_configured_pipeline(api_settings: Settings) -> None:
    settings = with_moderation(
        api_settings, text_rules=[REJECT_ALL_TEXT], image_rules=[REVIEW_ALL_IMAGES]
    )
    application = create_app(settings)

    async with LifespanManager(application):
        pipeline = application.state.moderation_pipeline

    assert isinstance(pipeline, ContentModerationPipeline)
    assert {"reject_all_text", "review_all_images"} <= set(pipeline.registry.names)


@pytest.mark.parametrize(
    "rules",
    [
        {"text_rules": ["tests.no_such_module:Rule"]},
        {"image_rules": ["tests.moderation_doubles:NoSuchRule"]},
        {"text_rules": ["no_such_builtin_rule"]},
        {"text_rules": ["tests.moderation_doubles:RejectAllImages"]},
    ],
    ids=["missing_module", "missing_class", "unknown_builtin", "wrong_kind"],
)
async def test_a_rule_that_cannot_be_loaded_aborts_the_start_up(
    api_settings: Settings, rules: dict[str, list[str]]
) -> None:
    application = create_app(with_moderation(api_settings, **rules))

    with pytest.raises(PluginLoadError):
        async with LifespanManager(application):
            pytest.fail("the application started with a broken moderation rule")
