// Every resource and resource-group name in the platform comes from here.
// Nothing else builds names inline.

@export()
@description('Project name used in resource names and tags.')
var project = 'agents'

@export()
@description('Names for one take-home slot. `slot` is the letter from Slack (e.g. "h").')
func names(slot string) object => {
  resourceGroups: {
    // Pre-created by Structured; we cannot create or delete groups.
    shared: 'slot-${slot}-rg1' // deployment entry point (main.bicep is deployed here)
    compute: 'slot-${slot}-rg3' // agent execution: sandbox group
    data: 'slot-${slot}-rg4' // workspace storage, Redis
  }
  sandboxGroup: 'sbg-${project}-${slot}'
  // User-assigned identity the sandbox group uses to mount BYO blob volumes.
  sandboxIdentity: 'id-${project}-sandbox-${slot}'
  // Storage names: 3-24 lowercase alphanumerics, globally unique.
  // 'st' + 'agents' + 'ws' + slot + 6 = 17 characters.
  workspaceStorage: 'st${project}ws${slot}${take(uniqueString(subscription().id, slot), 6)}'
  // Azure Managed Redis; the host name <name>.<region>.redis.azure.net is global.
  redis: 'redis-${project}-${slot}-${take(uniqueString(subscription().id, slot), 6)}'
}
