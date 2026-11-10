.PHONY: backend-run

backend-run:
	uv run --directory backend main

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

.PHONY: infra-format infra-format-check infra-lint infra-whatif infra-deploy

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
