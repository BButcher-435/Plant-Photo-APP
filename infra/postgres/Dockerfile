# PostgreSQL 16 + PostGIS 3 + pgvector for local development.
#
# Based on the official, multi-arch postgres image (amd64 and arm64, so it
# builds natively on Apple Silicon too). postgis/postgis images are amd64-only.
# The trixie variant keeps the same Debian release, and therefore the same
# glibc collation version, as the earlier postgis/postgis:16-3.7 base, so
# existing text indexes stay valid.
ARG POSTGRES_IMAGE=postgres:16-trixie
FROM ${POSTGRES_IMAGE}

# The official image already trusts the PGDG apt repository, which publishes
# PostGIS and pgvector builds for every supported PostgreSQL major version and
# architecture. No version pins: PGDG only keeps the latest build of each
# package, so an exact pin would break future builds.
# hadolint ignore=DL3008
RUN set -eux; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
        "postgresql-${PG_MAJOR}-postgis-3" \
        "postgresql-${PG_MAJOR}-postgis-3-scripts" \
        "postgresql-${PG_MAJOR}-pgvector"; \
    rm -rf /var/lib/apt/lists/*

# 20_circuif.sh enables every extension the application needs (postgis,
# pg_trgm, citext, vector) itself, so nothing depends on the postgis image's
# own init script. CR characters are stripped in case the build context came
# from a CRLF checkout: the entrypoint would otherwise fail on "bash\r" after
# initdb has already run, and later starts would skip the init scripts.
COPY --chmod=0755 initdb/ /docker-entrypoint-initdb.d/
RUN sed -i 's/\r$//' /docker-entrypoint-initdb.d/*.sh
