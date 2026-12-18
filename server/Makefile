# Run from server/. Everything runs in Docker; nothing is installed on the host.
COMPOSE := docker compose

.PHONY: up down restart logs ps build test test-unit openapi token tokens migrate revision backup-now offsite-now offsite-setup offsite-list psql

up:            ## build and start the stack
	$(COMPOSE) up -d --build

down:
	$(COMPOSE) down

restart:
	$(COMPOSE) restart api

logs:
	$(COMPOSE) logs -f --tail=100 api

ps:
	$(COMPOSE) ps

build:
	$(COMPOSE) build api

test: build    ## full test suite, API tests against a throwaway forgelab_test database
	$(COMPOSE) up -d db
	$(COMPOSE) run --rm --no-deps -T -e RUN_DB_TESTS=1 api pytest

test-unit: build  ## planner tests only, no database
	$(COMPOSE) run --rm --no-deps -T api pytest tests/planner

openapi: build ## export shared/openapi.json and docs/api.md
	$(COMPOSE) run --rm --no-deps -T -v "$(CURDIR)/..:/out" --user "$$(id -u):$$(id -g)" api python -m app.openapi_export /out

token:         ## make token NAME=iphone
	@test -n "$(NAME)" || (echo "usage: make token NAME=iphone" && exit 1)
	$(COMPOSE) exec api python -m app.tokens create $(NAME)

tokens:
	$(COMPOSE) exec api python -m app.tokens list

migrate:
	$(COMPOSE) exec api alembic upgrade head

revision:      ## make revision MSG="add something"
	$(COMPOSE) run --rm -T api alembic revision --autogenerate -m "$(MSG)"

backup-now:
	$(COMPOSE) exec backup /bin/bash /backup.sh --once

offsite-now:   ## copy the dumps to S3, encrypted, now
	$(COMPOSE) run --rm offsite --once

offsite-setup: ## one-time: S3 key, bucket and encryption passwords (hidden prompts)
	$(COMPOSE) run --rm --entrypoint /bin/sh offsite /offsite-setup.sh $(if $(FORCE),--force)

offsite-list:  ## list the encrypted copies in S3, with decrypted names
	$(COMPOSE) run --rm --entrypoint rclone offsite lsl forgelab-crypt:

psql:
	$(COMPOSE) exec db psql -U forgelab forgelab
