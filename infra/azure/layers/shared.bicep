// Layer: shared. Deployed into the shared resource group (slot-<x>-rg1), the
// same group main.bicep is deployed to. Holds user-assigned identities, so their
// principal IDs exist before the layers that grant them access.

@description('Name of the identity the sandbox group uses to mount BYO volumes (from common/naming.bicep).')
param identityName string

@description('Region for shared resources (eastus).')
param location string

@description('Tags applied to every resource in this layer.')
param tags object

var layerTags = union(tags, { layer: 'shared' })

resource sandboxIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30' = {
  name: identityName
  location: location
  tags: layerTags
}

output sandboxIdentityId string = sandboxIdentity.id
output sandboxIdentityPrincipalId string = sandboxIdentity.properties.principalId
output sandboxIdentityClientId string = sandboxIdentity.properties.clientId
