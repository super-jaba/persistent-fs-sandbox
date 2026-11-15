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

# --- Web frontend (frontend/, see frontend/README.md) ----------------------
WEB_DIR := frontend
WEB_NPM := npm --prefix $(WEB_DIR)

.PHONY: web-install web-dev web-build web-format web-lint web-test web-types

web-install:
	$(WEB_NPM) ci

web-dev:  # http://localhost:3000, proxying /api to the API on :8000 (make api-dev)
	$(WEB_NPM) run dev

web-build:  # static build in frontend/dist
	$(WEB_NPM) run build

web-format:
	$(WEB_NPM) run format

web-lint:  # oxlint, tsc and prettier --check
	$(WEB_NPM) run lint

web-test:
	$(WEB_NPM) test

# Types for frontend/src/api/schema.d.ts. From the API code by default; pass
# openapi=<url or file> to use another schema, e.g. http://localhost:8000/openapi.json.
web-types:
	@tmp=$$(mktemp -d) && trap 'rm -rf "$$tmp"' EXIT && \
	if [ -n "$(openapi)" ]; then src="$(openapi)"; else \
		uv run --directory $(BACKEND_DIR) python -I ../$(WEB_DIR)/scripts/dump_openapi.py > "$$tmp/openapi.json" && \
		src="$$tmp/openapi.json"; \
	fi && \
	cd $(WEB_DIR) && npx -y openapi-typescript@7 "$$src" -o src/api/schema.d.ts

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

# Names fixed by common/naming.bicep (no random suffix).
APP_RG          ?= slot-h-rg2
API_APP         ?= ca-agents-api-h-cus
MIGRATE_JOB     ?= job-agents-migrate-h-cus
WEB_APP         ?= ca-agents-web-h-cus
# The image the API runs now (empty before the first api-deploy). Infra deploys
# pass it on, so they never roll the app back. Recursive: only queried when used.
API_IMAGE       ?= $(shell az containerapp show --name $(API_APP) --resource-group $(APP_RG) \
                     --query "properties.template.containers[0].image" -o tsv 2>/dev/null)
# The disk image turn sandboxes start from, as the API runs it now; same reason.
SANDBOX_DISK_IMAGE_ID ?= $(shell az containerapp show --name $(API_APP) --resource-group $(APP_RG) \
                     --query "properties.template.containers[0].env[?name=='API_AZURE__SANDBOX_DISK_IMAGE_ID'].value | [0]" \
                     -o tsv 2>/dev/null)
# The image the web app runs now (empty before the first web-deploy); same reason.
WEB_IMAGE       ?= $(shell az containerapp show --name $(WEB_APP) --resource-group $(APP_RG) \
                     --query "properties.template.containers[0].image" -o tsv 2>/dev/null)
INFRA_IMAGES     = --parameters apiImage='$(API_IMAGE)' sandboxDiskImageId='$(SANDBOX_DISK_IMAGE_ID)' \
                   webImage='$(WEB_IMAGE)'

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
	az deployment group what-if $(INFRA_ARGS) $(INFRA_IMAGES)

infra-deploy: infra-lint
	az deployment group create $(INFRA_ARGS) $(INFRA_IMAGES) --confirm-with-what-if

# Prints the deployment outputs the API needs (API_AZURE__*, API_REDIS_URL), as lines for backend/apps/api/.env.
infra-outputs:
	@az deployment group show --resource-group $(INFRA_RG) --name $(INFRA_DEPLOYMENT) \
		--query properties.outputs -o json \
	| python3 $(INFRA_DIR)/scripts/outputs_to_env.py "$$(az account show --query id -o tsv)"

# --- API deployment (see "Deploying the API" in infra/azure/README.md) -------
# Order for a release: api-image -> api-migrate -> api-deploy.
# Registry and vault names carry a random suffix, so they come from the deployment.
INFRA_OUTPUT     = $(shell az deployment group show --resource-group $(INFRA_RG) --name $(INFRA_DEPLOYMENT) \
                     --query properties.outputs.$(1).value -o tsv)
API_TAG         ?= $(shell git rev-parse --short HEAD)
# acr (ACR Tasks, builds in Azure) or docker (local buildx for linux/amd64).
API_BUILDER     ?= acr
# Generated secrets. model-key (the Anthropic key) is set in Key Vault by hand.
API_SECRETS     ?= jwt-secret sandbox-auth
API_NEW_IMAGE    = $(call INFRA_OUTPUT,registryLoginServer)/api:$(API_TAG)

.PHONY: api-secrets sandbox-secrets api-image api-migrate api-deploy api-url api-logs

api-secrets:  # create missing API secrets in Key Vault; never prints or overwrites one
	@vault=$(call INFRA_OUTPUT,keyVaultName); \
	for name in $(API_SECRETS); do \
		if az keyvault secret show --vault-name $$vault --name $$name -o none 2>/dev/null; then \
			echo "$$name: exists, kept"; \
		else \
			tmp=$$(mktemp) && trap 'rm -f "$$tmp"' EXIT && \
			openssl rand -base64 48 | tr -d '\n' > "$$tmp" && \
			az keyvault secret set --vault-name $$vault --name $$name --file "$$tmp" -o none && \
			echo "$$name: created"; \
		fi; \
	done

# Group secrets can't reference Key Vault, so the egress proxy gets a copy.
# Rerun after changing sandbox-auth or model-key in Key Vault.
sandbox-secrets:  # copy sandbox-auth and model-key from Key Vault into the sandbox group
	uv run --directory $(BACKEND_DIR) python -I ../$(INFRA_DIR)/scripts/sync_sandbox_secrets.py \
		"$$(az account show --query id -o tsv)" $(call INFRA_OUTPUT,keyVaultName) \
		$(call INFRA_OUTPUT,sandboxResourceGroup) $(call INFRA_OUTPUT,sandboxGroupName) \
		$(call INFRA_OUTPUT,sandboxLocation)

api-image:  # build and push <registry>/api:<git sha> from a clean backend/ tree
	@test -z "$$(git status --porcelain -- backend)" || { echo "backend/ has uncommitted changes; commit first so the tag matches the code."; exit 1; }
ifeq ($(API_BUILDER),docker)
	az acr login --name $(call INFRA_OUTPUT,registryName)
	docker buildx build --platform linux/amd64 -f backend/apps/api/Dockerfile -t $(API_NEW_IMAGE) --push backend
else
	az acr build --registry $(call INFRA_OUTPUT,registryName) --image api:$(API_TAG) \
		--file backend/apps/api/Dockerfile backend
endif

api-migrate:  # run alembic upgrade head in Azure from <registry>/api:<API_TAG>
	$(INFRA_DIR)/scripts/api_migrate.sh $(MIGRATE_JOB) $(APP_RG) $(API_NEW_IMAGE)

api-deploy:  # roll the app and the migration job to <registry>/api:<API_TAG>
	$(MAKE) infra-deploy API_IMAGE=$(API_NEW_IMAGE)

api-url:
	@echo $(call INFRA_OUTPUT,apiUrl)

api-logs:
	az containerapp logs show --name $(API_APP) --resource-group $(APP_RG) --follow

# --- Web deployment (see "Deploying the web app" in infra/azure/README.md) ----
# Order for a release: web-image -> web-deploy. The image is built for the
# deployed API (VITE_API_URL is baked in), so rebuild it if the API URL changes.
WEB_TAG         ?= $(shell git rev-parse --short HEAD)
WEB_NEW_IMAGE    = $(call INFRA_OUTPUT,registryLoginServer)/web:$(WEB_TAG)

.PHONY: web-image web-deploy web-url web-logs

web-image:  # ACR Tasks build of <registry>/web:<git sha> from a clean frontend/ tree
	@test -z "$$(git status --porcelain -- $(WEB_DIR))" || { echo "$(WEB_DIR)/ has uncommitted changes; commit first so the tag matches the code."; exit 1; }
	@api=$(call INFRA_OUTPUT,apiUrl); test -n "$$api" || { echo "No API deployed yet (apiUrl is empty); run make api-deploy first."; exit 1; }; \
	az acr build --registry $(call INFRA_OUTPUT,registryName) --image web:$(WEB_TAG) \
		--build-arg VITE_API_URL=$$api --file $(WEB_DIR)/Dockerfile $(WEB_DIR)

web-deploy:  # roll the web app to <registry>/web:<WEB_TAG>
	$(MAKE) infra-deploy WEB_IMAGE=$(WEB_NEW_IMAGE)

web-url:
	@echo $(call INFRA_OUTPUT,webUrl)

web-logs:
	az containerapp logs show --name $(WEB_APP) --resource-group $(APP_RG) --follow

# --- Sandbox image (see "Sandbox image" in infra/azure/README.md) ------------
# Order for a release: sandbox-image-push -> sandbox-disk-image -> api-deploy with
# SANDBOX_DISK_IMAGE_ID set to the printed id.
SANDBOX_TAG       ?= $(shell git rev-parse --short HEAD)
SANDBOX_NEW_IMAGE  = $(call INFRA_OUTPUT,registryLoginServer)/sandbox:$(SANDBOX_TAG)

.PHONY: sandbox-image-push sandbox-disk-image

# The Dockerfile uses BuildKit cache mounts, which ACR Tasks can't build: local buildx.
sandbox-image-push:  # build and push <registry>/sandbox:<git sha> (linux/amd64) from a clean backend/ tree
	@test -z "$$(git status --porcelain -- backend)" || { echo "backend/ has uncommitted changes; commit first so the tag matches the code."; exit 1; }
	az acr login --name $(call INFRA_OUTPUT,registryName)
	docker buildx build --platform linux/amd64 -f $(BACKEND_DIR)/apps/sandbox/Dockerfile \
		-t $(SANDBOX_NEW_IMAGE) --push $(BACKEND_DIR)

# The aca CLI, not the SDK: SDK 0.1.0b4 builds disk images through an older endpoint
# that can't pull from ACR with the group's identity (RegistryAuthFailed).
sandbox-disk-image:  # build a disk image from <registry>/sandbox:<SANDBOX_TAG>; prints its id
	@aca -s "$$(az account show --query id -o tsv)" -g $(call INFRA_OUTPUT,sandboxResourceGroup) \
		--region $(call INFRA_OUTPUT,sandboxLocation) -o json \
		sandboxgroup disk create --group $(call INFRA_OUTPUT,sandboxGroupName) \
		--image $(SANDBOX_NEW_IMAGE) --name sandbox-$(SANDBOX_TAG) \
		--identity $(call INFRA_OUTPUT,sandboxIdentityId) --wait-timeout 1800 \
	| python3 -c 'import json, sys; print(json.load(sys.stdin)["id"])'
