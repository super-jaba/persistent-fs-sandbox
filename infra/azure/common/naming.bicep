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
    shared: 'slot-${slot}-rg1'   // deployment entry point (main.bicep is deployed here)
    compute: 'slot-${slot}-rg3'  // agent execution: sandbox group
  }
  sandboxGroup: 'sbg-${project}-${slot}'
}
