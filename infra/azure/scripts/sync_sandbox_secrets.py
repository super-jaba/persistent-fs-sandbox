"""Copy secrets from Key Vault into the sandbox group, for the egress proxy.

Key Vault is the only place a secret is set (``make api-secrets``, or by hand for
``model-key``). The API reads it from there; sandbox group secrets can't reference
Key Vault, so this copies the value into the group secret of the same name, under
the key the egress rules read. Values are never printed. A secret missing from the
vault is skipped. Used by ``make sandbox-secrets``; run with the backend venv
(``uv run --directory backend``), which has the sandbox SDK.

Usage: sync_sandbox_secrets.py <subscription> <vault> <resource-group> <group> <region>
"""

import subprocess
import sys

from azure.containerapps.sandbox import SandboxGroupClient, endpoint_for_region
from azure.identity import DefaultAzureCredential

# Key Vault secret (= sandbox group secret) -> key the egress rules read.
SECRETS = {
    "sandbox-auth": "VALUE",  # X-Sandbox-Auth on calls to the API's /internal routes
    "model-key": "API_KEY",  # X-Api-Key on calls to api.anthropic.com
}


def read_vault_secret(vault: str, name: str) -> str | None:
    result = subprocess.run(
        [
            "az",
            "keyvault",
            "secret",
            "show",
            "--vault-name",
            vault,
            "--name",
            name,
            "--query",
            "value",
            "-o",
            "tsv",
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        if "SecretNotFound" in result.stderr:
            return None
        sys.exit(f"Reading {name} from {vault} failed:\n{result.stderr}")
    return result.stdout.rstrip("\n")


def main() -> None:
    subscription, vault, resource_group, group, region = sys.argv[1:6]
    with SandboxGroupClient(
        endpoint_for_region(region),
        DefaultAzureCredential(),
        subscription_id=subscription,
        resource_group=resource_group,
        sandbox_group=group,
    ) as client:
        for name, key in SECRETS.items():
            value = read_vault_secret(vault, name)
            if value is None:
                print(f"{name}: not in {vault}, skipped")
                continue
            client.upsert_secret(name, {key: value})
            print(f"{name}: copied to {group} (key {key})")


if __name__ == "__main__":
    main()
