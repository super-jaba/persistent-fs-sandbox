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
