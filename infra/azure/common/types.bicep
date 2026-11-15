// Shared parameter shapes, so main.bicepparam and the layers agree on structure.

@export()
@description('Defaults applied to every sandbox created in the group (callers may override per sandbox).')
type sandboxGroupSettings = {
  @description('CPU cores per sandbox, e.g. "4". Pick a documented tier: XL = 4 cores / 8Gi / 80Gi.')
  cpu: string

  @description('Memory per sandbox, e.g. "8Gi".')
  memory: string

  @description('Disk per sandbox, e.g. "80Gi".')
  disk: string

  @minValue(60)
  @description('Default sandbox timeout in seconds.')
  timeoutSeconds: int
}

@export()
@description('Size and availability of the Azure Managed Redis cluster that holds live turn events.')
type redisClusterSettings = {
  @description('SKU, e.g. "Balanced_B0" (1 GB, the smallest). Azure Managed Redis cannot scale down.')
  sku: string

  @description('Replicate across two nodes. Can be turned on later but never off again.')
  highAvailability: 'Enabled' | 'Disabled'
}

@export()
@description('Size and version of the Postgres flexible server.')
type postgresServerSettings = {
  @description('Compute SKU, e.g. "Standard_B1ms".')
  sku: string

  @description('Compute tier matching the SKU.')
  tier: 'Burstable' | 'GeneralPurpose' | 'MemoryOptimized'

  @description('PostgreSQL major version, e.g. "18" (same as infra/local).')
  version: string

  @minValue(32)
  @description('Storage size in GiB. Can grow later, never shrink.')
  storageSizeGB: int

  @description('Run built-in PgBouncer (port 6432) and connect the API through it. Ignored on Burstable, which has none.')
  pgbouncer: bool

  @minValue(25)
  @maxValue(5000)
  @description('Server max_connections. Set explicitly: a SKU change keeps the old value instead of the new SKU\'s default. Takes effect on a server restart.')
  maxConnections: int
}

@export()
@description('An API env var whose value is a Key Vault secret. The secret must exist before the app is deployed (make api-secrets).')
type keyVaultEnvSecret = {
  @description('Env var name, e.g. "API_JWT_SECRET".')
  env: string

  @description('Secret name in the vault, e.g. "jwt-secret". Also the container app secret name.')
  secret: string
}
