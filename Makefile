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

.PHONY: infra-lint infra-whatif infra-deploy

infra-lint:
	az bicep build --file $(INFRA_DIR)/main.bicep --stdout > /dev/null
	az bicep lint --file $(INFRA_DIR)/main.bicep

infra-whatif: infra-lint
	az deployment group what-if $(INFRA_ARGS)

infra-deploy: infra-lint
	az deployment group create $(INFRA_ARGS) --confirm-with-what-if
