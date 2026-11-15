---
name: azure-bicep
description: Conventions and procedures for the Bicep in infra/azure. Use before adding or changing any Azure resource, layer, role assignment or deploy command for the agent platform.
---

# Azure Bicep conventions (infra/azure)

## Never

- **Never delete a resource group** or run anything that can: no `az group delete`,
  no `--mode Complete`. The `slot-h-rg1..rg5` groups were pre-created by Structured
  and we cannot recreate them. Deploys use the default Incremental mode only.
- Never put secrets in `.bicep` or `.bicepparam` files. Secrets go into Key Vault by hand.
- Never deploy outside eastus / eastus2 / centralus, or use VM sizes other than D2/D4/D8.

## Structure

```
main.bicep             entry point, deployed to slot-<x>-rg1; one module per layer
main.bicepparam        slot, regions, sizes (committed)
common/naming.bicep    names(slot) -> every resource and resource-group name
common/roles.bicep     roleIds -> built-in role definition GUIDs by readable name
common/types.bicep     shared parameter types
layers/<name>.bicep    everything that lives in one resource group
```

Layer -> resource group (names come from `common/naming.bicep`):

| Layer | Group | Purpose |
|---|---|---|
| shared | rg1 | user-assigned identities, ACR, Key Vault |
| app | rg2 | Log Analytics, ACA environment, API Container App, migration job, web Container App |
| compute | rg3 | ACA sandbox group |
| data | rg4 | workspace storage, Redis, Postgres |
| - | rg5 | scratch; never referenced by main.bicep |

Read `main.bicep` for what actually exists today; this table is the intended split.

## Rules

1. **One-way dependencies, passed as params.** shared -> data, shared -> compute,
   shared + data + compute -> app.
   `main.bicep` passes outputs (IDs, endpoints, principal IDs) into the next layer.
   Layers never use `existing` to reach into another layer.
2. **Names only come from `common/naming.bicep`.** Add a key there; never build a name inline.
3. **Identities are user-assigned and live in the shared layer**, so their principal
   IDs exist before anything that uses them (avoids the AcrPull/Key Vault chicken-and-egg).
4. **A role assignment lives in the layer of the resource it grants access to**, takes the
   principal ID as a param, is scoped to the resource (not the group), is named
   `guid(resource.id, principalId, roleId)`, and always sets `principalType`.
   When the identity is created in the same layer, its principal ID is unknown until
   deploy time (BCP120): use the identity's resource ID in the `guid` instead.
   Our account is a guest and cannot query Graph, so `--assignee <name>` and
   assignments without `principalType` fail.
5. **Only assign roles Structured allows:** Reader, Contributor, Storage Blob / Queue /
   Table Data Reader or Contributor, Key Vault Secrets User or Officer, AcrPull, AcrPush,
   Monitoring Reader, Monitoring Metrics Publisher, Container Apps SandboxGroup Data Owner.
   Add the GUID to `common/roles.bicep` when first used. Anything else fails with AuthorizationFailed.
6. **Each layer takes its own `location` param.** Region limits:
   sandboxes eastus2, Postgres centralus, Cosmos eastus2, everything else eastus.
   Exceptions we chose: workspace storage sits in eastus2 next to the sandboxes; the API
   (Container Apps) and Redis sit in centralus next to Postgres, because every
   sandbox -> Postgres path goes through the API. The data layer therefore takes
   `postgresLocation` and `redisLocation`; Log Analytics keeps `logAnalyticsLocation`
   (eastus, where it was created). Location is immutable: moving a resource means a
   new name in `common/naming.bicep` and a hand-run cut-over (see README).
   Redis is Azure Managed Redis (`Microsoft.Cache/redisEnterprise`); Azure Cache for
   Redis is retiring and closed to new customers.
7. **Tags:** `main.bicep` sets `project`, `slot`, `managedBy`; each layer adds `layer`.
8. **Inline first.** Keep a resource inline in its layer. Move it to `modules/` only when it
   has real configuration or is used twice.
9. **Every param has `@description`.** Shapes shared between `main` and a layer go in `common/types.bicep`.

## Adding a resource

1. Pick the layer by the table above. If the layer file does not exist, create
   `layers/<name>.bicep` and add a `module` for it in `main.bicep` with
   `scope: resourceGroup(n.resourceGroups.<name>)`.
2. Add its name to `common/naming.bicep` (and the group, if new).
3. Declare the resource in the layer; expose what others need as `output`s.
4. Wire params/outputs through `main.bicep`; add new param values to `main.bicepparam`.
5. Run `make infra-lint`, then `make infra-whatif`. Read the what-if: it must show only
   the changes you intended, and no deletes.
6. `make infra-deploy` (shows what-if again and asks to confirm).
7. Update the "What is deployed" table in `infra/azure/README.md`.

## Gotchas

- **Preview APIs** (e.g. `Microsoft.App/sandboxGroups@2026-02-01-preview`) may have no
  Bicep types: suppress with `#disable-next-line BCP081` on that resource only.
- **Key Vault soft delete** keeps a deleted vault's name for 90 days and purging needs
  subscription rights we lack. Keep purge protection off; add a name seed if a vault must be recreated.
- **Container App images:** `apiImage` defaults to empty (no app or job), and `make`
  passes the image the app runs now (`API_IMAGE`), so infra deploys never roll it back.
  Release with `make api-image`, `make api-migrate`, `make api-deploy`. The web app works
  the same way (`webImage`, `WEB_IMAGE`; `make web-image`, `make web-deploy`).
- **The web origin in `corsOrigins` is a literal** (`https://<webApp>.<environment default
  domain>`): renaming the web app or the environment changes it, so update `main.bicepparam`
  in the same change, or the browser fails CORS on the API and on Blob.
- **Log Analytics lives in the app layer**, so the ACA environment reads its key with
  `listKeys()` locally; never pass a shared key through module outputs.
- **Postgres child resources** (databases, administrators, firewall rules) conflict
  when updated in parallel: chain them with `dependsOn`.
- **Key Vault references** in a Container App fail the revision if the secret doesn't
  exist yet: create secrets (`make api-secrets`) before the first `make api-deploy`.
- **Sandbox group VNet subnet is immutable** once set. Size it before connecting.
- **Sandbox sizes are tiers** (XL = 4 cores / 8 GiB / 80 GiB). Keep cpu/memory/disk on a tier.
- **Stale `az` default group:** if commands hit an unexpected group, run
  `az config get defaults` and `az config unset defaults.group`.
