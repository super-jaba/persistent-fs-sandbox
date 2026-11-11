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
