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
| shared | `slot-h-rg1` | User-assigned identity `id-agents-api-h` (the API and its migration job) | eastus |
| shared | `slot-h-rg1` | User-assigned identity `id-agents-web-h` (the web app's image pull; AcrPull only) | eastus |
| shared | `slot-h-rg1` | Container registry `cragentsh<suffix>` (Basic, admin user off): AcrPull for the API, web and sandbox identities | eastus |
| shared | `slot-h-rg1` | Key Vault `kv-agents-h-<suffix>` (RBAC, purge protection off) for API secrets: Secrets User for the API identity, Secrets Officer for `developerPrincipalIds`. Secrets are created by `make api-secrets`, never by Bicep | eastus |
| data | `slot-h-rg4` | Storage account `stagentswsh<suffix>` for workspace files: soft delete and versioning, CORS for signed links (`corsOrigins`), Storage Blob Data Contributor for the sandbox identity and `developerPrincipalIds`; shared-key access off (use `--auth-mode login` with `az storage`) | eastus2 |
| data | `slot-h-rg4` | Azure Managed Redis `redis-agents-h-cus-<suffix>` (`Balanced_B0`, HA off) for live turn events: TLS on port 10000, `EnterpriseCluster`, no persistence, access keys off. Entra ID only: `developerPrincipalIds` and `redisDataPrincipalIds` get the `default` access policy | centralus |
| data | `slot-h-rg4` | Postgres flexible server `psql-agents-h-<suffix>` (General Purpose D2ds_v5, PostgreSQL 18, 32 GB, database `app`). The API and the migration job connect directly on 5432; built-in PgBouncer is off (`postgresSettings.pgbouncer`). Server-wide `statement_timeout` 30 s, `idle_in_transaction_session_timeout` 60 s and `max_connections` 859 (`postgresSettings.maxConnections`; static, so it needs a server restart). Entra ID only, no password: the API identity is the Entra admin. Firewall allows Azure services (0.0.0.0) only | centralus |
| compute | `slot-h-rg3` | ACA sandbox group `sbg-agents-h`, with the sandbox identity attached; SandboxGroup Data Owner for the API identity | eastus2 |
| app | `slot-h-rg2` | Log Analytics `log-agents-h` | eastus |
| app | `slot-h-rg2` | Container Apps environment `cae-agents-h-cus`, API app `ca-agents-api-h-cus` (public ingress, 1-3 replicas, never scaled to zero) and manual job `job-agents-migrate-h-cus` (`alembic upgrade head`). The app and job exist only once an image is deployed | centralus |
| app | `slot-h-rg2` | Web app `ca-agents-web-h-cus`: nginx serving the frontend build (public ingress, 0.25 vCPU / 0.5 GiB, 1-2 replicas). Exists only once a web image is deployed | centralus |

The API identity also gets Storage Blob Data Contributor on the workspace
account and the Redis `default` access policy.

`rg1` also hosts the deployment record (`main.bicep` is deployed there). `rg5`
is scratch and is never touched by `main.bicep`.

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
make infra-outputs  # print the API_AZURE__* and API_REDIS_URL lines for backend/apps/api/.env
make api-url        # the deployed API's URL (see Deploying the API)
make web-url        # the deployed frontend's URL (see Deploying the web app)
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

- `defaultTimeoutSeconds` (3600): the docs do not say whether this is idle
  time or total lifetime. It is the last-resort cutoff for a turn sandbox, so
  it stays above the longest turn (`API_TURN_TIMEOUT_S`, 1800) either way.
- Not in Bicep: egress policy, disk images and volumes. The API sets the egress
  policy and volume on every sandbox it creates; disk images are built with
  `make sandbox-disk-image`.
- VNet connection: add with ACR / private networking. The VNet subnet cannot
  be changed once set.
- `sandboxDataOwnerPrincipalIds` and `redisDataPrincipalIds` are for extra
  identities only; the API identity is wired in by `main.bicep`.

## Sandbox image

Every turn runs in a new sandbox booted from a disk image built from
`backend/apps/sandbox/Dockerfile` (the turn runner and the document libraries the
agent's scripts use). Release a new one in order:

```bash
make sandbox-image-push   # buildx linux/amd64 -> <registry>/sandbox:<git sha> (clean backend/ tree)
make sandbox-disk-image   # disk image from that tag; prints its id
make api-deploy SANDBOX_DISK_IMAGE_ID=<id>   # the API creates new turns from it
```

- The image is built locally with buildx: its Dockerfile uses BuildKit cache
  mounts, which ACR Tasks can't build.
- The sandbox group pulls from ACR with its user-assigned identity (AcrPull).
  `sandbox-disk-image` uses the `aca` CLI: the Python SDK (0.1.0b4) creates disk
  images through an older endpoint that fails the registry pull
  (`RegistryAuthFailed`).
- `make infra-deploy` passes the disk image the API runs now
  (`SANDBOX_DISK_IMAGE_ID`, read from the app), so infra deploys never switch it.
- Creating a sandbox fails (`Secret 'model-key' not found`) until every secret
  the egress policy references is in the group: run `make sandbox-secrets` after
  setting `model-key` in Key Vault.
- Old disk images aren't deleted automatically. Delete one by exact id once no
  deployed API uses it: `aca sandboxgroup disk delete --group sbg-agents-h --id <id>`.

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

## Deploying the API

The API image (`backend/apps/api/Dockerfile`) runs both the API and the
migration job. Tags are the git commit (`api:<sha>`), so `make api-image`
refuses a dirty `backend/` tree.

**First deploy**, in order:

```bash
make infra-deploy   # everything except the app and job (no image yet)
make api-secrets    # creates jwt-secret and sandbox-auth in Key Vault if missing (never printed or overwritten)
make sandbox-secrets  # copies sandbox-auth (and model-key, once set) into the sandbox group
make api-image      # ACR Tasks build of api:<sha>; API_BUILDER=docker builds locally instead
make api-deploy     # creates the app and the job on that image
make api-migrate    # alembic upgrade head in Azure
make api-url        # https://ca-agents-api-h-cus.<env domain>
```

**Every release after that:** `make api-image`, `make api-migrate` (switches the
job to the new image first, so the schema moves before the app does), then
`make api-deploy`. Keep migrations additive, because the old app keeps serving
during the gap. `make api-logs` follows the app's console logs.

`make infra-deploy` passes the image the app is already running
(`API_IMAGE`), so infra changes never roll the app back.

**How the pieces connect:**

- The app and the job run as `id-agents-api-h` (`AZURE_CLIENT_ID` is set), and
  every Azure call uses `DefaultAzureCredential`: Blob, the sandbox group, Key
  Vault references and the registry pull.
- **Postgres is Entra only.** `API_DATABASE_URL` names the identity as the user
  and has no password; with `API_DATABASE_ENTRA_AUTH=true` each new connection
  sends a fresh token (`core.infra.database.use_entra_auth`). The identity is the
  server's Entra admin, so it also owns migrations. That gives it more rights than
  the app strictly needs, which is accepted for v1.
- **Connections:** each API replica keeps up to 30 (`API_DATABASE_POOL_SIZE` 20
  plus `API_DATABASE_MAX_OVERFLOW` 10), so 90 at 3 replicas, against about 859 on
  D2ds_v5. When replicas outgrow that, set `postgresSettings.pgbouncer` (General
  Purpose or higher): the server runs built-in PgBouncer in transaction mode, and
  Bicep points the API at port 6432 with `API_DATABASE_PGBOUNCER=true`, which turns
  off asyncpg's prepared statement caches. Migrations always connect directly,
  and lift the server-wide `statement_timeout` for their own transaction.
- The Postgres firewall allows any Azure-hosted source (0.0.0.0), because
  consumption Container Apps have no fixed outbound IP. Entra-only auth is the
  guard. There is no rule for laptops; add one by hand (by exact IP) to use psql.
- Secrets reach the app as Key Vault references (`apiKeyVaultSecrets` in
  `main.bicepparam`). A referenced secret must exist before `make api-deploy`,
  or the revision fails to start.
- **Key Vault is the only place secrets are set.** Sandbox group secrets can't
  reference it, so `make sandbox-secrets` copies them for the egress proxy:
  `sandbox-auth` (group key `VALUE`, sent as `X-Sandbox-Auth`; the API checks the
  same value as `API_SANDBOX_AUTH_SECRET`) and `model-key` (key `API_KEY`, set in
  Key Vault by hand). To rotate one, change it in Key Vault, run
  `make sandbox-secrets`, then restart the API revision.
- `API_INTERNAL_BASE_URL` is the app's public URL: sandboxes reach `/internal`
  through it, because they cannot reach internal-only ingress.

**Limits to know:**

- The API and Redis run in centralus next to Postgres: the sandboxes reach
  Postgres only through the API, and one request makes 5-12 sequential queries
  (eastus to centralus is about 25 ms per round trip). Crossing regions now:
  one HTTP call per runner request (sandbox, eastus2 -> API), the sandbox
  control plane and Blob calls from the API (centralus -> eastus2).
  Container Apps in centralus aren't on Structured's tested list.
- ACA ingress cuts requests at 240 s: SSE clients reconnect with `Last-Event-ID`.
- Right after the first deploy, the AcrPull grant can take minutes to apply. If
  the first revision fails to pull, run `make api-deploy` again.

## Deploying the web app

The frontend (`frontend/`) ships as an image (`frontend/Dockerfile`): the Vite
build, served by unprivileged nginx on port 8080 (`frontend/nginx.conf`). It runs as
`ca-agents-web-h-cus` in the same environment as the API. Tags are the git commit
(`web:<sha>`), so `make web-image` refuses a dirty `frontend/` tree.

**First deploy** (the API must be deployed already):

```bash
make infra-deploy   # creates id-agents-web-h and its AcrPull; adds the web origin to CORS
make web-image      # ACR Tasks build of web:<sha>, for the deployed API's URL
make web-deploy     # creates the web app on that image
make web-url        # https://ca-agents-web-h-cus.<env domain>
```

**Every release after that:** `make web-image`, then `make web-deploy`. `make web-logs`
follows nginx's logs. `make infra-deploy` and `make api-deploy` pass the image the web
app runs now (`WEB_IMAGE`), so they never roll it back.

**How the pieces connect:**

- The browser calls the API directly (no proxy). `VITE_API_URL` is baked into the
  bundle at build time from the `apiUrl` output, so if the API URL changes (a
  region move), rebuild and redeploy the web image.
- `corsOrigins` in `main.bicepparam` lists the web app's origin as a literal
  (`https://<webApp>.<environment default domain>`). It feeds both
  `API_CORS_ORIGINS` and the workspace storage CORS rules (signed-link uploads and
  downloads). It is written out because computing it would make the data layer
  depend on the app layer. Update it if the environment or the web app gets a new name.
- nginx serves `index.html` (`no-cache`) for any path that isn't a file, so client
  routes like `/w/<id>` survive a reload; `/assets/*` has hashed names and is
  cached for a year. `/healthz` answers the probes.
- The web app has its own identity with AcrPull only: it doesn't need Blob, Redis,
  Postgres or the sandboxes, so the API identity's rights are not shared with it.
- Right after the first deploy, the AcrPull grant can take minutes to apply. If
  the first revision fails to pull, run `make web-deploy` again.

## Moving the API region (one-time cut-over)

Location can't change in place, so the API, its job, its environment and Redis
got new `-cus` names when they moved from eastus/eastus2 to centralus. Deploys
are Incremental: the old resources stay until deleted by hand.

1. Wait until no turn is running. Redis holds only live state (event streams,
   heartbeats, the launch doorbell); running turns would lose them.
2. Deploy, passing the images the old app runs (`make` reads them from the new
   app's name, which doesn't exist yet):

   ```bash
   make infra-deploy \
     API_IMAGE=$(az containerapp show --name ca-agents-api-h -g slot-h-rg2 \
       --query "properties.template.containers[0].image" -o tsv) \
     SANDBOX_DISK_IMAGE_ID=$(az containerapp show --name ca-agents-api-h -g slot-h-rg2 \
       --query "properties.template.containers[0].env[?name=='API_AZURE__SANDBOX_DISK_IMAGE_ID'].value | [0]" -o tsv)
   ```

   The what-if it shows must contain only creates. A new environment can take 20 minutes.
3. Stop the old app right away (deactivating its revision stops every replica).
   Both apps' recovery loops launch turns from the same Postgres, and a turn the
   old one launches writes its events to the old Redis:

   ```bash
   az containerapp revision deactivate --name ca-agents-api-h -g slot-h-rg2 \
     --revision $(az containerapp show --name ca-agents-api-h -g slot-h-rg2 --query properties.latestRevisionName -o tsv)
   ```
4. `make api-migrate` (a no-op when the schema is current), `make api-url`, then
   check `/health` and run a full turn. Set `VITE_API_URL` to the new URL (and
   rebuild the web image: `make web-image web-deploy`) and
   take `API_REDIS_URL` for local `.env` files from `make infra-outputs`.
   To roll back, `az containerapp revision activate` the old revision.
5. Once the new app has run cleanly, delete the old app, job, environment
   (`slot-h-rg2`) and Redis (`slot-h-rg4`) one at a time by exact resource id.
   Never delete a group.
