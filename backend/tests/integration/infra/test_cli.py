"""``python -m app.cli bootstrap-storage``."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

from app.cli import main
from app.core.config import StorageSettings, get_settings
from app.core.storage import ObjectStorage, public_read_policy

pytestmark = pytest.mark.integration

_BACKEND_DIR = Path(__file__).resolve().parents[3]


def _storage_env(storage_settings: StorageSettings, endpoint: str) -> dict[str, str]:
    return {
        "CIRCUIF_STORAGE__ENDPOINT_URL": endpoint,
        "CIRCUIF_STORAGE__ACCESS_KEY": storage_settings.access_key.get_secret_value(),
        "CIRCUIF_STORAGE__SECRET_KEY": storage_settings.secret_key.get_secret_value(),
        "CIRCUIF_STORAGE__ORIGINALS_BUCKET": storage_settings.originals_bucket,
        "CIRCUIF_STORAGE__PUBLIC_BUCKET": storage_settings.public_bucket,
    }


@pytest.fixture
def storage_env(
    monkeypatch: pytest.MonkeyPatch, storage_settings: StorageSettings
) -> Iterator[pytest.MonkeyPatch]:
    """Point the process settings at the test buckets for the duration of a test."""
    for name, value in _storage_env(storage_settings, str(storage_settings.endpoint_url)).items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    yield monkeypatch
    monkeypatch.undo()
    get_settings.cache_clear()


async def test_bootstrap_storage_creates_buckets(
    storage_env: pytest.MonkeyPatch, storage: ObjectStorage, storage_settings: StorageSettings
) -> None:
    # main() runs its own event loop (asyncio.run), so call it off this loop.
    assert await asyncio.to_thread(main, ["bootstrap-storage", "--attempts", "1"]) == 0

    await storage.ping()
    policy = await storage.client.get_bucket_policy(Bucket=storage_settings.public_bucket)
    assert (
        public_read_policy(storage_settings.public_bucket)["Statement"][0]["Sid"]
        in policy["Policy"]
    )
    with pytest.raises(ClientError):
        await storage.client.get_bucket_policy(Bucket=storage_settings.originals_bucket)

    # A rerun re-asserts that the originals bucket is private.
    originals = storage_settings.originals_bucket
    await storage.client.put_bucket_policy(
        Bucket=originals, Policy=json.dumps(public_read_policy(originals))
    )
    assert await asyncio.to_thread(main, ["bootstrap-storage", "--attempts", "1"]) == 0
    with pytest.raises(ClientError):
        await storage.client.get_bucket_policy(Bucket=originals)


def test_bootstrap_storage_fails_when_storage_is_unreachable(
    storage_env: pytest.MonkeyPatch,
) -> None:
    storage_env.setenv("CIRCUIF_STORAGE__ENDPOINT_URL", "http://127.0.0.1:1")
    get_settings.cache_clear()

    assert main(["bootstrap-storage", "--attempts", "2", "--delay", "0"]) == 1


def test_module_entry_point_exit_code(storage_settings: StorageSettings) -> None:
    env = {
        **_storage_env(storage_settings, "http://127.0.0.1:1"),
        "PATH": "/usr/bin:/bin",
        "CIRCUIF_ENVIRONMENT": "test",
    }

    result = subprocess.run(
        [sys.executable, "-m", "app.cli", "bootstrap-storage", "--attempts", "1"],
        cwd=_BACKEND_DIR,
        env=env,
        capture_output=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == 1
    assert b"storage_bootstrap_failed" in result.stdout
