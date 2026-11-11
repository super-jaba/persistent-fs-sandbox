// Layer: agent compute. Deployed into the compute resource group (slot-<x>-rg3).
// Holds the ACA sandbox group that runs agent sessions, and who may use it.

import { roleIds } from '../common/roles.bicep'
import { sandboxGroupSettings } from '../common/types.bicep'

@description('Sandbox group name (from common/naming.bicep).')
param sandboxGroupName string

@description('Region. ACA Sandboxes are only available to us in eastus2.')
param location string

@description('Default size, count cap and timeout for sandboxes.')
param settings sandboxGroupSettings

@description('Object IDs of managed identities that may create and drive sandboxes (data plane). Empty = only principals that inherit the role from the resource group.')
param dataOwnerPrincipalIds string[] = []

@description('Resource ID of the user-assigned identity the group uses to mount BYO blob volumes (from the shared layer).')
param groupIdentityId string

@description('Tags applied to every resource in this layer.')
param tags object

var layerTags = union(tags, { layer: 'compute' })

// Preview API: Bicep may have no type info for it (BCP081). That is expected.
#disable-next-line BCP081
resource sandboxGroup 'Microsoft.App/sandboxGroups@2026-02-01-preview' = {
  name: sandboxGroupName
  location: location
  tags: layerTags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${groupIdentityId}': {}
    }
  }
  properties: {
    defaultCpu: settings.cpu
    defaultMemory: settings.memory
    defaultDisk: settings.disk
    defaultTimeoutSeconds: settings.timeoutSeconds
  }
}

// Data-plane access: create sandboxes, run commands, snapshot.
// Assigned on the group itself, not the resource group, so the grant stays narrow.
resource dataOwners 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for principalId in dataOwnerPrincipalIds: {
    name: guid(sandboxGroup.id, principalId, roleIds.sandboxGroupDataOwner)
    scope: sandboxGroup
    properties: {
      roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.sandboxGroupDataOwner)
      principalId: principalId
      principalType: 'ServicePrincipal' // skips the Graph lookup, which our guest account cannot do
    }
  }
]

output sandboxGroupId string = sandboxGroup.id
output sandboxGroupName string = sandboxGroup.name
output location string = sandboxGroup.location
