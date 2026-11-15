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
    app: 'slot-${slot}-rg2' // API container app, migration job, logs
    compute: 'slot-${slot}-rg3' // agent execution: sandbox group
    data: 'slot-${slot}-rg4' // workspace storage, Redis, Postgres
  }
  sandboxGroup: 'sbg-${project}-${slot}'
  // User-assigned identity the sandbox group uses to mount BYO blob volumes.
  sandboxIdentity: 'id-${project}-sandbox-${slot}'
  // User-assigned identity the API and its migration job run as.
  apiIdentity: 'id-${project}-api-${slot}'
  // User-assigned identity the web app pulls its image with (AcrPull only).
  webIdentity: 'id-${project}-web-${slot}'
  // Globally unique names below end in the same 6-character suffix.
  // Storage names: 3-24 lowercase alphanumerics.
  // 'st' + 'agents' + 'ws' + slot + 6 = 17 characters.
  workspaceStorage: 'st${project}ws${slot}${take(uniqueString(subscription().id, slot), 6)}'
  // Azure Managed Redis; the host name <name>.<region>.redis.azure.net is global.
  // '-cus' (and on the app names below): moved to centralus next to Postgres.
  // Location can't change in place, so a move takes new names.
  redis: 'redis-${project}-${slot}-cus-${take(uniqueString(subscription().id, slot), 6)}'
  // Registry names: 5-50 alphanumerics, no hyphens.
  registry: 'cr${project}${slot}${take(uniqueString(subscription().id, slot), 6)}'
  // Key Vault names: 3-24 characters; a deleted vault keeps its name for 90 days.
  keyVault: 'kv-${project}-${slot}-${take(uniqueString(subscription().id, slot), 6)}'
  postgres: 'psql-${project}-${slot}-${take(uniqueString(subscription().id, slot), 6)}'
  logAnalytics: 'log-${project}-${slot}'
  appEnvironment: 'cae-${project}-${slot}-cus'
  apiApp: 'ca-${project}-api-${slot}-cus'
  webApp: 'ca-${project}-web-${slot}-cus'
  migrateJob: 'job-${project}-migrate-${slot}-cus'
}
