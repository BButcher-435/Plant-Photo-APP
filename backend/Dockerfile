# Circuif backend image (API, Celery worker/beat, Alembic, CLI).
#
# Targets:
#   runtime (default) - production: locked runtime dependencies only, non-root,
#                       CIRCUIF_ENVIRONMENT=production.
#   dev               - runtime dependencies + the "dev" group (pytest, ruff,
#                       mypy); docker compose bind-mounts ./backend over /app.
#
# Neither target declares a HEALTHCHECK: the same image runs the API, Celery
# worker and beat, and only the API serves HTTP, so an image-level HTTP probe
# would mark every worker/beat container unhealthy. Health checks are declared
# per service by the deployment (docker-compose.yml: the api probes
# /health/live, the worker answers a Celery remote-control ping).
#
# The virtualenv lives in /opt/venv instead of /app/.venv so that the
# development bind mount of the source tree does not hide it.

ARG PYTHON_IMAGE=python:3.12-slim
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.11.32
# Unprivileged application user. The dev image is built with the host UID/GID
# so files written into the bind-mounted source tree (migrations, tool caches)
# stay owned by the developer.
ARG APP_UID=10001
ARG APP_GID=10001

FROM ${UV_IMAGE} AS uv

# ---------------------------------------------------------------------------
# Common base: interpreter settings and the application user.
# ---------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS base
ARG APP_UID
ARG APP_GID

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_PYTHON=/usr/local/bin/python3 \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy

RUN if [ "${APP_UID}" = "0" ] || [ "${APP_GID}" = "0" ]; then \
        echo "APP_UID/APP_GID must not be 0: the application never runs as root" >&2; exit 1; \
    fi \
    && groupadd --system --non-unique --gid "${APP_GID}" circuif \
    && useradd --system --non-unique --uid "${APP_UID}" --gid "${APP_GID}" \
        --create-home --home-dir /home/circuif --shell /usr/sbin/nologin circuif

WORKDIR /app

# ---------------------------------------------------------------------------
# Third-party dependencies, strictly from uv.lock (--frozen). They only
# depend on pyproject.toml + uv.lock, so source edits never invalidate them.
# ---------------------------------------------------------------------------
FROM base AS venv-runtime
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    uv sync --frozen --no-dev --no-install-project --compile-bytecode

FROM base AS venv-dev
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    uv sync --frozen --group dev --no-install-project --compile-bytecode

# Application source without the test suite and developer scripts (both ship in
# the dev image only).
FROM base AS source
COPY . /src
RUN rm -rf /src/tests /src/scripts

# ---------------------------------------------------------------------------
# dev: every backend service in docker compose, plus tests and linters.
# /app is owned by the application user so tool caches also work without the
# bind mount (e.g. in CI).
# ---------------------------------------------------------------------------
FROM base AS dev
ARG APP_UID
ARG APP_GID
COPY --from=venv-dev /opt/venv /opt/venv
COPY --chown=${APP_UID}:${APP_GID} . /app
# Editable install of the project itself (package metadata plus a path entry
# for /app): a tiny layer on top of the cached dependency layer.
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --group dev \
    && chown "${APP_UID}:${APP_GID}" /app
# Numeric, so runtimes can verify the user is not root (runAsNonRoot).
USER ${APP_UID}:${APP_GID}
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--ws-max-size", "65536", "--reload"]

# ---------------------------------------------------------------------------
# runtime: production image (last stage, hence the default build target).
# Source files stay root-owned, i.e. read-only for the application user.
# uvicorn reads WEB_CONCURRENCY (worker processes) and FORWARDED_ALLOW_IPS
# (trusted reverse proxies) from the environment.
# --ws-max-size: the direct-message WebSocket accepts small client frames only
# (the upper bound of CIRCUIF_MESSAGES__WS_MAX_FRAME_BYTES).
# ---------------------------------------------------------------------------
FROM base AS runtime
ARG APP_UID
ARG APP_GID
# Fail closed: the settings default is "development", which accepts the public
# development JWT secret, refresh pepper and storage credentials. With this
# default a deployment that forgets to configure real secrets refuses to start
# instead of running with known keys. Override it explicitly for staging.
ENV CIRCUIF_ENVIRONMENT=production
COPY --from=venv-runtime /opt/venv /opt/venv
COPY --from=source /src /app
RUN --mount=from=uv,source=/uv,target=/usr/local/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev
USER ${APP_UID}:${APP_GID}
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--ws-max-size", "65536"]
