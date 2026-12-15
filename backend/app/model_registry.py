"""Import every ORM model so that ``Base.metadata`` is complete.

Used by Alembic (autogenerate / ``alembic check``), the test-suite and the
application at startup (string based relationships and foreign keys can only be
resolved once every mapped table is registered). Adding a module with models
means adding one import line here.
"""

from __future__ import annotations

from app.core.db import Base
from app.events import models as events_models
from app.modules.agenda import models as agenda_models
from app.modules.auth import models as auth_models
from app.modules.badges import models as badges_models
from app.modules.contests import models as contests_models
from app.modules.map import models as map_models
from app.modules.media import models as media_models
from app.modules.messages import models as messages_models
from app.modules.notifications import models as notifications_models
from app.modules.observations import models as observations_models
from app.modules.settings import models as settings_models
from app.modules.social import models as social_models
from app.modules.species import models as species_models

MODEL_MODULES = (
    auth_models,
    settings_models,
    species_models,
    media_models,
    observations_models,
    agenda_models,
    map_models,
    notifications_models,
    social_models,
    messages_models,
    contests_models,
    badges_models,
    events_models,
)

metadata = Base.metadata

__all__ = ["MODEL_MODULES", "Base", "metadata"]
