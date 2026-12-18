"""The badge rule registry is built and validated when the application starts.

A rule plugin path in ``badges.rule_plugins`` passes settings validation even
when it cannot be imported or is not a usable rule; the application must
refuse to start with it instead of answering every request that needs the
registry (award listings, badge administration) with a 500.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from asgi_lifespan import LifespanManager

from app.core.config import BadgeSettings, Settings
from app.core.plugins import PluginLoadError
from app.main import create_app
from app.modules.badges import router as badges_router
from app.modules.badges.rules import BadgeRuleRegistry, build_rule_registry

API = "/api/v1"
WELL_FORMED_PLUGIN = "tests.unit.badges.rule_plugins:SpeciesInCategoriesRule"


def _with_plugins(settings: Settings, *plugins: str) -> Settings:
    return settings.model_copy(update={"badges": BadgeSettings(rule_plugins=list(plugins))})


@pytest.mark.parametrize(
    "plugin",
    [
        "tests.no_such_module:Rule",
        "tests.unit.badges.rule_plugins:NoSuchRule",
        "tests.unit.badges.rule_plugins:AsyncRule",
    ],
)
async def test_a_rule_plugin_that_cannot_be_loaded_aborts_the_start_up(
    api_settings: Settings, clean_database: None, flush_redis: None, plugin: str
) -> None:
    application = create_app(_with_plugins(api_settings, plugin))

    with pytest.raises(PluginLoadError):
        async with LifespanManager(application):
            pytest.fail("the application started with a broken badge rule plugin")


async def test_the_registry_is_built_once_at_start_up(
    api_settings: Settings,
    clean_database: None,
    flush_redis: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = _with_plugins(api_settings, WELL_FORMED_PLUGIN)
    built: list[Settings] = []

    def counting_build(settings: Settings) -> BadgeRuleRegistry:
        built.append(settings)
        return build_rule_registry(settings)

    monkeypatch.setattr(badges_router, "build_rule_registry", counting_build)
    application = create_app(settings)

    async with LifespanManager(application):
        # Built (plugins included) before any request, then reused by every request.
        assert built == [settings]
        registry = application.state.badge_rule_registry
        assert isinstance(registry, BadgeRuleRegistry)
        assert "species_in_categories" in registry
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=application), base_url="http://test"
        ) as client:
            for _ in range(2):
                # The registry dependency resolves before the user lookup answers 404.
                response = await client.get(f"{API}/users/{uuid.uuid4()}/badges")
                assert response.status_code == 404, response.text
                assert response.json()["code"] == "user_not_found"
        assert built == [settings]
        assert application.state.badge_rule_registry is registry
