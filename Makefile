# Circuif developer commands. Run `make` (or `make help`) to list them.
#
# Everything runs through docker compose except `test-local`, which uses the
# host virtualenv in backend/.venv (create it with `cd backend && uv sync`).

SHELL := /bin/bash
.DEFAULT_GOAL := help

COMPOSE ?= docker compose
BACKEND_DIR := backend
# One-off backend container without starting the rest of the stack.
BACKEND_RUN := $(COMPOSE) run --rm --no-deps api

# Build the dev image with the host UID/GID so files the containers write into
# the bind-mounted source tree stay owned by the developer (matters on Linux).
# Root is skipped on purpose: the image refuses to run the app as UID 0, so on
# a root-owned checkout the targets that write into it (format, makemigration,
# tool caches of lint/typecheck) fail - use a regular user account instead.
HOST_UID := $(shell id -u)
ifneq ($(HOST_UID),0)
export APP_UID ?= $(HOST_UID)
export APP_GID ?= $(shell id -g)
endif

.PHONY: help up down logs ps build restart migrate makemigration seed test perf coverage \
	test-broker test-local lint format typecheck docs openapi docs-check shell psql redis-cli clean

help: ## Show this help
	@echo "Usage: make <target> [var=value]"
	@echo
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z_-]+:.*## / {printf "  \033[36m%-15s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

up: ## Build images, start the whole stack in the background and print the URLs
	$(COMPOSE) up --build --detach
	@echo
	@echo "API:                 http://$$($(COMPOSE) port api 8000)"
	@echo "API docs:            http://$$($(COMPOSE) port api 8000)/docs"
	@echo "RabbitMQ management: http://$$($(COMPOSE) port rabbitmq 15672)"
	@echo "S3 API (RustFS):     http://$$($(COMPOSE) port rustfs 9000)"
	@echo "RustFS console:      http://$$($(COMPOSE) port rustfs 9001)"
	@echo "Follow the logs with: make logs"

down: ## Stop and remove the containers (data volumes are kept)
	$(COMPOSE) down

logs: ## Follow logs of all services, or one of them: make logs s=api
	$(COMPOSE) logs --follow --tail=200 $(s)

ps: ## Show service status and health
	$(COMPOSE) ps --all

build: ## Build (or rebuild) the images
	$(COMPOSE) build

restart: ## Restart all services, or one of them: make restart s=worker
	$(COMPOSE) restart $(s)

migrate: ## Apply database migrations (alembic upgrade head)
	$(COMPOSE) run --rm init alembic upgrade head

makemigration: ## Autogenerate a migration from model changes: make makemigration m="add foo"
	@if [ -z "$(m)" ]; then echo 'Usage: make makemigration m="short description"' >&2; exit 2; fi
	$(COMPOSE) run --rm api alembic revision --autogenerate -m "$(m)"

# The seed refuses to run next to a live Celery worker (the dev lifecycle beat and
# relay would process seeded data before the seed completes it), so worker and
# beat are stopped while it runs and started again afterwards. `run` starts the
# dependencies first (init: migrations and buckets).
seed: ## Load idempotent demo data (Turkish nature content); stops worker and beat meanwhile: make seed [password=...]
	@running="$$($(COMPOSE) ps --status running --services worker beat | tr '\n' ' ')"; \
	if [ -n "$${running// /}" ]; then echo "Stopping $$running while seeding"; $(COMPOSE) stop $$running; fi; \
	status=0; $(COMPOSE) run --rm api python -m app.cli seed $(if $(password),--password "$(password)") || status=$$?; \
	if [ -n "$${running// /}" ]; then $(COMPOSE) start $$running; fi; \
	exit $$status

# A -m inside args overrides the default selection (pytest keeps the last -m).
test: test-broker ## Run the test suite except perf in a container: make test args="-k auth -x"
	$(COMPOSE) run --rm api pytest -m "not perf" $(args)

perf: test-broker ## Run the latency tests: make perf args="-k feed"
	$(COMPOSE) run --rm api pytest -m perf $(args)

coverage: ## Run make test with line and branch coverage of app/ (gate: 90 %)
	$(MAKE) test args="--cov --cov-report=term-missing:skip-covered $(args)"

# The tests use their own vhost (RABBITMQ_TEST_VHOST, default circuif_test):
# sharing the dev vhost would let the running dev worker consume test tasks and
# the test worker consume dev tasks. RabbitMQ only creates the default vhost by
# itself, so the test vhost is added here; every step is idempotent.
test-broker: ## Create the RabbitMQ test vhost in the compose broker (make test runs it)
	$(COMPOSE) up --detach --wait rabbitmq
	$(COMPOSE) exec -T rabbitmq sh -euc '\
		rabbitmqctl -q list_vhosts name | grep -qxF "$$CIRCUIF_TEST_VHOST" \
			|| rabbitmqctl -q add_vhost "$$CIRCUIF_TEST_VHOST"; \
		rabbitmqctl -q set_permissions -p "$$CIRCUIF_TEST_VHOST" "$$RABBITMQ_DEFAULT_USER" ".*" ".*" ".*"'

test-local: ## Run the test suite on the host with backend/.venv
	cd $(BACKEND_DIR) && .venv/bin/pytest $(args)

lint: ## Check code style (ruff check + ruff format --check)
	$(BACKEND_RUN) sh -c 'ruff check . && ruff format --check .'

format: ## Auto-fix lint findings and format the code
	$(BACKEND_RUN) sh -c 'ruff check --fix . && ruff format .'

typecheck: ## Static type check (mypy, strict)
	$(BACKEND_RUN) mypy app scripts

# The docs live outside backend/, so the repository is mounted at /repo.
docs: ## Regenerate docs/er-diagram.md from the models (template: docs/templates/)
	$(COMPOSE) run --rm --no-deps -v "$(CURDIR):/repo" api python scripts/docs_tool.py --repo-root /repo er

openapi: ## Regenerate docs/openapi.json (the OpenAPI document of the real API, default settings)
	$(COMPOSE) run --rm --no-deps -v "$(CURDIR):/repo" api python scripts/docs_tool.py --repo-root /repo openapi

docs-check: ## Check the docs against the code (ER document, OpenAPI export, names, FK policies, links)
	$(COMPOSE) run --rm --no-deps -v "$(CURDIR):/repo:ro" api python scripts/docs_tool.py --repo-root /repo check

shell: ## Open a shell in the running api container
	$(COMPOSE) exec api bash

psql: ## Open psql on the development database
	$(COMPOSE) exec postgres sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'

redis-cli: ## Open redis-cli
	$(COMPOSE) exec redis redis-cli

clean: ## Remove containers AND data volumes: make clean CONFIRM=yes
	@if [ "$(CONFIRM)" != "yes" ]; then \
		echo "This deletes every local data volume (database, broker, object storage)." >&2; \
		echo "Re-run with: make clean CONFIRM=yes" >&2; \
		exit 1; \
	fi
	$(COMPOSE) down --volumes --remove-orphans
