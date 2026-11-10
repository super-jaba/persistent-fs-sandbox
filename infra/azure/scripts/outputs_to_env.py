"""Print main.bicep deployment outputs as API_AZURE__* lines for apps/api/.env.

Reads ``az deployment group show --query properties.outputs -o json`` on stdin and
the subscription id from the first argument. Used by ``make infra-outputs``.
"""

import json
import sys

# .env key -> main.bicep output name
OUTPUTS = {
    "API_AZURE__STORAGE_ACCOUNT": "workspaceStorageName",
    "API_AZURE__STORAGE_ACCOUNT_ID": "workspaceStorageId",
    "API_AZURE__SANDBOX_RESOURCE_GROUP": "sandboxResourceGroup",
    "API_AZURE__SANDBOX_GROUP": "sandboxGroupName",
    "API_AZURE__SANDBOX_REGION": "sandboxLocation",
    "API_AZURE__SANDBOX_VOLUME_IDENTITY_ID": "sandboxIdentityId",
}


def main() -> None:
    outputs = {k: v["value"] for k, v in json.load(sys.stdin).items()}
    missing = [name for name in OUTPUTS.values() if name not in outputs]
    if missing:
        sys.exit(f"Deployment has no outputs {missing}; run 'make infra-deploy' first.")
    print(f"API_AZURE__SUBSCRIPTION_ID={sys.argv[1]}")
    for key, name in OUTPUTS.items():
        print(f"{key}={outputs[name]}")


if __name__ == "__main__":
    main()
