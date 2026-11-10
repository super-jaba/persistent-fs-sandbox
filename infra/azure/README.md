# infra/azure

Bicep for the agent platform on the Structured take-home subscription.

> **Never delete a resource group.** The five `slot-h-rg1..rg5` groups were
> created for us and we cannot recreate them. Deploys here use the default
> *Incremental* mode, which only creates and updates. Do not add
> `--mode Complete` or `az group delete` anywhere.

## What is deployed

| Layer | Resource group | Resources | Region |
|---|---|---|---|
| compute | `slot-h-rg3` | ACA sandbox group `sbg-agents-h` | eastus2 |

`rg1` hosts the deployment record (`main.bicep` is deployed there) and will
hold shared resources later. `rg2`, `rg4` are reserved for app and data
layers. `rg5` is scratch and is never touched by `main.bicep`.

## Conventions

Structure, rules and the "add a resource" procedure live in the Claude Code skill
[`.claude/skills/azure-bicep/SKILL.md`](.claude/skills/azure-bicep/SKILL.md).
Read it before changing anything here. Claude Code loads it automatically when
working on files in `infra/azure/`.

## Commands

From the repo root, after `az login`:

```bash
make infra-lint     # compile + lint, no Azure calls
make infra-whatif   # show what would change
make infra-deploy   # what-if, confirm, deploy
```

Check the sandbox group after deploying:

```bash
aca sandboxgroup get --name sbg-agents-h --resource-group slot-h-rg3
```

## Sandbox sizing

Defaults match the documented **XL** tier: 4 cores, 8 GiB, 80 GiB disk.
The assignment budgets 6 GB per active session, with no container above 8 GB.

## Open items

- `defaultTimeoutSeconds` (1800): the docs do not say whether this is idle
  time or total lifetime. Verify before relying on it for auto-suspend.
- Not in Bicep yet: egress policy, custom disk images, volumes. The Bicep
  docs give no schema for them; configure via the `aca` CLI or SDK once the
  design settles where the Claude Agent SDK runs (inside the sandbox or not).
- Group identity and VNet connection: add with ACR / private networking.
  The VNet subnet cannot be changed once set.
- Add the API's managed identity to `sandboxDataOwnerPrincipalIds` once it exists.
