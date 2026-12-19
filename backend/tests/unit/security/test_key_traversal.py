"""Client-supplied object keys cannot leave their bucket.

The only object key a client sends is a badge's ``icon_key`` (moderators,
``badge:manage``); every other key is built by the server from ids. The icon
URL is ``<public base>/<quoted key>`` and clients normalise dot segments
(RFC 3986 5.2.4), so a key such as ``../circuif-originals/ingested/...`` would
point outside the public bucket, and ``./ingested/...`` would slip past the
prefix check. Such keys are refused on write (422 ``invalid_icon_key``) and
never turned into a URL on read.
"""

from __future__ import annotations

from urllib.parse import urljoin, urlsplit

import pytest

from app.core.config import StorageSettings
from app.core.storage import ObjectStorage
from app.modules.badges.service import is_servable_icon_key

_PUBLIC_BASE = "https://cdn.circuif.example/circuif-public"

_TRAVERSALS = [
    "../circuif-originals/ingested/badge_icon/2026/12/system/x.png",
    "badges/../../circuif-originals/x.png",
    "badges/..",
    "..",
    "./ingested/badge_icon/2026/12/system/x.png",
    "./uploads/badge_icon/2026/12/system/x.png",
    "badges/./first.svg",
    "badges//first.svg",
    "badges/",
    "badges\\..\\..\\circuif-originals\\x.png",
    "..\\ingested\\x.png",
]


@pytest.mark.parametrize("key", _TRAVERSALS)
def test_dot_segments_and_backslashes_are_not_servable(key: str) -> None:
    assert is_servable_icon_key(key) is False


@pytest.mark.parametrize(
    "key",
    [
        "badges/first_discovery.svg",
        "badges/..hidden.svg",
        "badges/v1.2/first.svg",
        "badges/%2e%2e/first.svg",
    ],
)
async def test_plain_names_stay_servable_and_inside_the_public_bucket(key: str) -> None:
    storage = ObjectStorage()
    await storage.init(StorageSettings(public_base_url=_PUBLIC_BASE))
    try:
        url = storage.public_url(key)
    finally:
        await storage.close()
    # Resolve dot segments the way a client does.
    resolved = urlsplit(urljoin(url, urlsplit(url).path))

    assert is_servable_icon_key(key) is True
    assert resolved.path.startswith("/circuif-public/badges/")
