using 'main.bicep'

// No secrets in this file. It is committed.

param slot = 'h'

// Region limits from Structured's sandbox handout:
//   ACA Sandboxes -> eastus2 only; Postgres -> centralus only; everything else eastus.
// The sandboxes reach Postgres only through the API, and a request makes 5-12
// sequential queries, so the API sits next to Postgres; Redis (used only by the
// API) sits next to the API. What still crosses regions is one call per runner
// request (sandbox -> API) and the sandbox control plane, in eastus2.
// Workspace storage sits next to the sandboxes that mount it.
param sharedLocation = 'eastus'
param storageLocation = 'eastus2'
param sandboxLocation = 'eastus2'
param postgresLocation = 'centralus'
param appLocation = 'centralus'
param redisLocation = 'centralus'
param logAnalyticsLocation = 'eastus'

// Frontend origins: the API allows them (CORS), and so does workspace storage,
// because browsers upload and download files straight to Blob. The web app's
// origin is its FQDN: <webApp name>.<environment default domain>. It is written
// out because the data layer can't depend on the app layer; change it if the
// environment or the web app is ever renamed.
param corsOrigins = [
  'http://localhost:3000'
  'https://ca-agents-web-h-cus.calmcoast-e7024f99.centralus.azurecontainerapps.io'
]

// Developers running the API locally (user object IDs, not secrets).
param developerPrincipalIds = [
  '836d4e6c-33b7-4f19-9b4c-1f542e0cc3d9' // Pavel Kononov
]

// Sized for the assignment: 6 GB per active session plus headroom, under the
// 8 GB per-container cap. Matches the documented XL tier (4 cores / 8 GiB / 80 GiB).
// One sandbox per turn. The timeout is Azure's last-resort cutoff: above the
// longest turn (API_TURN_TIMEOUT_S, 1800) plus the runner's final save and report.
param sandboxSettings = {
  cpu: '4'
  memory: '8Gi'
  disk: '80Gi'
  timeoutSeconds: 3600
}

param sandboxDataOwnerPrincipalIds = []

// Live turn events only (not durable). B0 is 1 GB; without HA it costs about
// $12/month (eastus2, pay-as-you-go). HA can be turned on later, never off.
param redisSettings = {
  sku: 'Balanced_B0'
  highAvailability: 'Disabled'
}

param redisDataPrincipalIds = []

// General Purpose, 2 vCores / 8 GiB (about $140/month with 32 GB): no CPU credits
// to run out under load, and about 859 connections. B1ms (1 vCore, 50 connections)
// is too tight for 3 API replicas with 30 connections each (90 here, directly).
// PgBouncer is off: at 3 replicas there is nothing to share, and transaction
// pooling costs a prepare round trip per query. Turn it on (GP or higher) when
// replicas × 30 nears the server's limit. Same major version as infra/local.
// maxConnections is D2ds_v5's default; scaling from B1ms kept B1ms's 50, so it is
// pinned here. Change it with the SKU.
param postgresSettings = {
  sku: 'Standard_D2ds_v5'
  tier: 'GeneralPurpose'
  version: '18'
  storageSizeGB: 32
  pgbouncer: false
  maxConnections: 859
}

// API env vars read from Key Vault; `make api-secrets` creates missing secrets.
// sandbox-auth is also copied to the sandbox group (`make sandbox-secrets`), where
// the egress proxy reads it to add X-Sandbox-Auth.
param apiKeyVaultSecrets = [
  { env: 'API_JWT_SECRET', secret: 'jwt-secret' }
  { env: 'API_SANDBOX_AUTH_SECRET', secret: 'sandbox-auth' }
]
