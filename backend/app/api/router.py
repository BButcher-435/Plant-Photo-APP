"""The versioned HTTP API: every module router, mounted under ``settings.api_prefix``.

``app.main.create_app`` includes :data:`api_router` with the prefix
``settings.api_prefix`` (``/api/v1``). Each module adds exactly one
``include_router`` line below for its router (which carries the module's own
prefix and tags, e.g. ``APIRouter(prefix="/auth", tags=["auth"])``). Health
probes are not part of the versioned API and stay in :mod:`app.api.health`.

Every route's response model inherits :class:`app.core.schemas.PublicSchema`;
``tests/integration/api/test_openapi_privacy.py`` checks every route mounted
here.
"""

from __future__ import annotations

from fastapi import APIRouter

from app.modules.auth.router import router as auth_router
from app.modules.media.router import router as media_router
from app.modules.observations.review_router import router as review_router
from app.modules.observations.router import router as observations_router
from app.modules.species.router import router as species_router

api_router = APIRouter()
api_router.include_router(auth_router)
api_router.include_router(species_router)
api_router.include_router(media_router)
api_router.include_router(observations_router)
api_router.include_router(review_router)
