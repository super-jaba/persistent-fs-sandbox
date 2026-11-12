.PHONY: backend-run format lint test

backend-run:
	uv run --directory backend main

# --- Backend formatting / linting -------------------------------------------
# Scope to one workspace member with `package=<name>` (packages/* or apps/*);
# omit it to cover the whole backend. Paths are relative to backend/.
BACKEND_DIR := backend
FMT_PATH    := $(if $(package),$(patsubst $(BACKEND_DIR)/%,%,$(firstword $(wildcard $(BACKEND_DIR)/packages/$(package) $(BACKEND_DIR)/apps/$(package)))),.)

format:
	@test -n "$(FMT_PATH)" || { echo "Unknown package '$(package)'"; exit 1; }
	uv run --directory $(BACKEND_DIR) ruff check --select I --fix $(FMT_PATH)
	uv run --directory $(BACKEND_DIR) ruff format $(FMT_PATH)

lint:
	@test -n "$(FMT_PATH)" || { echo "Unknown package '$(package)'"; exit 1; }
	uv run --directory $(BACKEND_DIR) ruff check $(FMT_PATH)
	uv run --directory $(BACKEND_DIR) ruff format --check $(FMT_PATH)

test:
	@test -n "$(FMT_PATH)" || { echo "Unknown package '$(package)'"; exit 1; }
	uv run --directory $(BACKEND_DIR) pytest $(FMT_PATH)

# --- API (backend/apps/api) ------------------------------------------------
# Settings come from backend/apps/api/.env; env vars on the command line win.
API_DIR := $(BACKEND_DIR)/apps/api

CORE_DIR := $(BACKEND_DIR)/packages/core

.PHONY: env api-env core-env api-run api-dev

env: api-env core-env  # create every backend .env from its example

api-env:  # create apps/api/.env from the example, keeping an existing one
	@test -f $(API_DIR)/.env && echo "$(API_DIR)/.env already exists" || cp $(API_DIR)/.env.example $(API_DIR)/.env

core-env:  # create packages/core/.env (used by Alembic), keeping an existing one
	@test -f $(CORE_DIR)/.env && echo "$(CORE_DIR)/.env already exists" || cp $(CORE_DIR)/.env.example $(CORE_DIR)/.env

api-run:
	uv run --directory $(BACKEND_DIR) api

api-dev:  # debug mode: docs enabled, auto-reload
	API_DEBUG=true uv run --directory $(BACKEND_DIR) api

# --- Sandbox runner (backend/apps/sandbox) ---------------------------------
# Runs one turn locally against the stub API (scripts/spikes/stub_internal_api.py).
# With ANTHROPIC_API_KEY set, the CLI gets its own config dir next to the
# workspace, as in the sandbox. Without it, the CLI uses your Claude login, and the
# transcript picks up your account's context (e.g. your email address).
SANDBOX_IMAGE ?= agents-sandbox:dev
STUB_STATE    ?= /tmp/stub-conversation.json
STUB_TURN     ?= /tmp/stub-turn.json

.PHONY: sandbox-run sandbox-stub-api sandbox-image

sandbox-run:  # make sandbox-run spec=/tmp/stub-turn.json workspace=/tmp/ws
	@test -n "$(spec)" -a -n "$(workspace)" || { echo 'Usage: make sandbox-run spec=<turn.json> workspace=<dir>'; exit 1; }
	@test -n "$$ANTHROPIC_API_KEY" || echo "ANTHROPIC_API_KEY is not set: using your Claude login (account context leaks into the transcript)"
	@mkdir -p $(workspace)
	$(if $(ANTHROPIC_API_KEY),CLAUDE_CONFIG_DIR=$(abspath $(workspace)).claude-config) \
		RUNNER_WORKSPACE_DIR=$(abspath $(workspace)) \
		uv run --directory $(BACKEND_DIR) runner $(abspath $(spec))

sandbox-stub-api:  # make sandbox-stub-api prompt="..." [args="--conflict"]
	@test -n "$(prompt)" || { echo 'Usage: make sandbox-stub-api prompt="<message>" [args="..."]'; exit 1; }
	uv run --directory $(BACKEND_DIR) python ../scripts/spikes/stub_internal_api.py \
		--state $(STUB_STATE) --turn-json $(STUB_TURN) --prompt "$(prompt)" $(args)

sandbox-image:  # make sandbox-image [platform=linux/amd64] (context: backend/)
	docker build $(if $(platform),--platform $(platform)) \
		-f $(BACKEND_DIR)/apps/sandbox/Dockerfile -t $(SANDBOX_IMAGE) $(BACKEND_DIR)

# --- Database migrations (see backend/.claude/skills/alembic-migrations) -----
# One migration per branch; regenerate rather than hand-edit.
ALEMBIC := uv run --directory $(BACKEND_DIR) alembic

.PHONY: migration-new migration-up migration-down migration-head

migration-new:  # make migration-new message="add documents table"
	@test -n "$(strip $(message))" || { echo 'Usage: make migration-new message="<description>"'; exit 1; }
	$(ALEMBIC) revision --autogenerate -m "$(message)"

migration-up:
	$(ALEMBIC) upgrade head

migration-down:
	$(ALEMBIC) downgrade -1

migration-head:
	$(ALEMBIC) heads --verbose

# --- Local infra (see infra/local/README.md) --------------------------------
# Local-only services (Postgres, Redis); credentials match the backend .env.example files.
LOCAL_COMPOSE := docker compose -f infra/local/compose.yaml

.PHONY: infra-local-up infra-local-down infra-local-reset infra-local-logs

infra-local-up:  # start and wait until healthy
	$(LOCAL_COMPOSE) up -d --wait

infra-local-down:  # stop, keeping data
	$(LOCAL_COMPOSE) down

infra-local-reset:  # stop and DELETE the local data volumes
	$(LOCAL_COMPOSE) down -v

infra-local-logs:
	$(LOCAL_COMPOSE) logs -f

# --- Azure infra (see infra/azure/README.md) --------------------------------
# main.bicep is deployed to the shared group; layers target their own groups.
# Incremental mode only: never delete or "Complete"-mode a resource group.
INFRA_DIR        := infra/azure
INFRA_RG         ?= slot-h-rg1
INFRA_DEPLOYMENT ?= agents
INFRA_ARGS       := --resource-group $(INFRA_RG) --name $(INFRA_DEPLOYMENT) \
                    --template-file $(INFRA_DIR)/main.bicep \
                    --parameters $(INFRA_DIR)/main.bicepparam

INFRA_SOURCES    := $(shell find $(INFRA_DIR) -name '*.bicep' -o -name '*.bicepparam')

.PHONY: infra-format infra-format-check infra-lint infra-whatif infra-deploy infra-outputs

infra-format:
	@for f in $(INFRA_SOURCES); do az bicep format --file $$f || exit 1; done

# Formats a scratch copy and diffs it against the tree; fails on any drift.
infra-format-check:
	@tmp=$$(mktemp -d) && trap 'rm -rf "$$tmp"' EXIT && \
	cp -R $(INFRA_DIR)/. "$$tmp" && \
	for f in $(INFRA_SOURCES); do az bicep format --file "$$tmp/$${f#$(INFRA_DIR)/}" || exit 1; done && \
	diff -ru $(INFRA_DIR) "$$tmp" || { echo "Bicep files are not formatted; run 'make infra-format'."; exit 1; }

infra-lint: infra-format-check
	az bicep build --file $(INFRA_DIR)/main.bicep --stdout > /dev/null
	az bicep lint --file $(INFRA_DIR)/main.bicep

infra-whatif: infra-lint
	az deployment group what-if $(INFRA_ARGS)

infra-deploy: infra-lint
	az deployment group create $(INFRA_ARGS) --confirm-with-what-if

# Prints the deployment outputs the API needs (API_AZURE__*, API_REDIS_URL), as lines for backend/apps/api/.env.
infra-outputs:
	@az deployment group show --resource-group $(INFRA_RG) --name $(INFRA_DEPLOYMENT) \
		--query properties.outputs -o json \
	| python3 $(INFRA_DIR)/scripts/outputs_to_env.py "$$(az account show --query id -o tsv)"
