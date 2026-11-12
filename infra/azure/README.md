# infra/azure

Bicep for the agent platform on the Structured take-home subscription.

> **Never delete a resource group.** The five `slot-h-rg1..rg5` groups were
> created for us and we cannot recreate them. Deploys here use the default
> *Incremental* mode, which only creates and updates. Do not add
> `--mode Complete` or `az group delete` anywhere.

## What is deployed

| Layer | Resource group | Resources | Region |
|---|---|---|---|
| shared | `slot-h-rg1` | User-assigned identity `id-agents-sandbox-h` (sandbox volume mounts) | eastus |
| data | `slot-h-rg4` | Storage account `stagentswsh<suffix>` for workspace files: soft delete and versioning, CORS for signed links, Storage Blob Data Contributor for the sandbox identity and `developerPrincipalIds`; shared-key access off (use `--auth-mode login` with `az storage`) | eastus2 |
| data | `slot-h-rg4` | Azure Managed Redis `redis-agents-h-<suffix>` (`Balanced_B0`, HA off) for live turn events: TLS on port 10000, `EnterpriseCluster`, no persistence, access keys off. Entra ID only: `developerPrincipalIds` and `redisDataPrincipalIds` get the `default` access policy | eastus2 |
| compute | `slot-h-rg3` | ACA sandbox group `sbg-agents-h`, with the sandbox identity attached | eastus2 |

`rg1` also hosts the deployment record (`main.bicep` is deployed there).
`rg2` is reserved for the app layer. `rg5` is scratch and is never touched by
`main.bicep`.

The app creates one blob container per workspace at runtime and mounts it into
sandboxes as an `AzureBlobByo` volume; containers are not in Bicep.

> **Never delete a blob container while a sandbox volume points at it.** The
> mount keeps serving reads from cache and reports writes as successful, so data
> is lost silently. Delete the sandboxes, then the volume, then the container.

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
make infra-outputs  # print the API_AZURE__* lines for backend/apps/api/.env
```

Check the sandbox group after deploying:

```bash
aca sandboxgroup get --name sbg-agents-h --resource-group slot-h-rg3
aca sandboxgroup identity show --group sbg-agents-h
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
- VNet connection: add with ACR / private networking. The VNet subnet cannot
  be changed once set.
- Add the API's managed identity to `sandboxDataOwnerPrincipalIds` and
  `redisDataPrincipalIds` once it exists.

## Redis

Azure Managed Redis (`Microsoft.Cache/redisEnterprise`), not Azure Cache for
Redis, which is retiring and closed to new customers.

- Connect with TLS to `<host>:10000` (`make infra-outputs` prints `API_REDIS_URL`).
  The username is the caller's Entra object ID and the password an Entra token for
  `https://redis.azure.com/.default`, refreshed before it expires (`redis-entraid`
  in Python). Locally the token comes from `az login`.
- Access policy assignments are Redis data access, not Azure RBAC, so the
  allowed-role list does not apply to them.
- High availability can be turned on later (`redisSettings.highAvailability`)
  but never off. The cluster cannot scale down either.
- Check it: `az redisenterprise test-connection --name <name> -g slot-h-rg4 --auth entra`.
