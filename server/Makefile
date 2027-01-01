# Run from server/. Everything runs in Docker; nothing is installed on the host.
COMPOSE := docker compose

# Which commit this is, for GET /health: the short commit (+ if there are uncommitted changes) and how many commits.
export GIT_SHA := $(shell sha=$$(git rev-parse --short=7 HEAD 2>/dev/null) && { git diff --quiet HEAD -- . ../shared && echo $$sha || echo $$sha+; })
export GIT_BUILD := $(shell [ "$$(git rev-parse --is-shallow-repository 2>/dev/null)" = false ] && git rev-list --count HEAD)

.PHONY: up down restart logs ps build test test-unit openapi owner-code home-add migrate revision backup-now offsite-now offsite-setup offsite-list psql photos mcp-role mcp-connections mcp-disconnect mcp-up mcp-down mcp-logs mcp-public mcp-private mcp-public-status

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

owner-code:    ## a one-time code that makes your Sign in with Apple the owner's
	$(COMPOSE) exec api python -m app.owner_code

home-add:      ## tick something on the home gym's checklist: make home-add KIT=trx
	$(COMPOSE) exec -T api python -m app.home_kit $(KIT)

photos:        ## download the exercise photos, or bring them up to date
	$(COMPOSE) run --rm --no-deps -T api python -m app.photos

mcp-role:      ## make or update the MCP server's three database logins
	$(COMPOSE) run --rm -T api python -m app.mcp_server.role

mcp-connections:  ## which AI clients are connected, and as whom
	$(COMPOSE) run --rm -T api python -m app.mcp_server.connections

mcp-disconnect:   ## cut one off: make mcp-disconnect ID=<number>, or ID=all
	$(COMPOSE) run --rm -T api python -m app.mcp_server.connections off $(ID)

mcp-up:        ## build and start the MCP server on 127.0.0.1
	$(COMPOSE) --profile mcp up -d --build mcp

mcp-down:
	$(COMPOSE) --profile mcp rm -sf mcp

mcp-logs:
	$(COMPOSE) --profile mcp logs -f --tail=100 mcp

mcp-public:    ## put the MCP server, and nothing else, on the internet (Tailscale Funnel)
	$(COMPOSE) --profile mcp --profile mcp-public up -d --no-deps mcp-tailscale

mcp-private:   ## take it off the internet again
	$(COMPOSE) --profile mcp-public rm -sf mcp-tailscale

mcp-public-status:
	$(COMPOSE) --profile mcp-public exec mcp-tailscale tailscale funnel status

migrate:
	$(COMPOSE) exec api alembic upgrade head

revision:      ## make revision MSG="add something"
	$(COMPOSE) run --rm -T -v "$(CURDIR)/migrations/versions:/app/migrations/versions" --user "$$(id -u):$$(id -g)" api alembic revision --autogenerate -m "$(MSG)"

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
