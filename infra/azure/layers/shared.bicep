// Layer: shared. Deployed into the shared resource group (slot-<x>-rg1), the
// same group main.bicep is deployed to. Holds user-assigned identities, so their
// principal IDs exist before the layers that grant them access, plus the image
// registry and the Key Vault the API reads its secrets from.

import { roleIds } from '../common/roles.bicep'

@description('Name of the identity the sandbox group uses to mount BYO volumes (from common/naming.bicep).')
param identityName string

@description('Name of the identity the API and its migration job run as (from common/naming.bicep).')
param apiIdentityName string

@description('Name of the identity the web app pulls its image with (from common/naming.bicep).')
param webIdentityName string

@description('Container registry name (from common/naming.bicep).')
param registryName string

@description('Key Vault name (from common/naming.bicep).')
param keyVaultName string

@description('Object IDs of developers; granted Key Vault Secrets Officer so they can set the API secrets by hand.')
param developerPrincipalIds string[] = []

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

resource apiIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30' = {
  name: apiIdentityName
  location: location
  tags: layerTags
}

resource webIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30' = {
  name: webIdentityName
  location: location
  tags: layerTags
}

// API image now; the sandbox disk image later.
resource registry 'Microsoft.ContainerRegistry/registries@2025-04-01' = {
  name: registryName
  location: location
  tags: layerTags
  sku: {
    name: 'Basic'
  }
  properties: {
    adminUserEnabled: false // pulls use managed identities, pushes use az login
    anonymousPullEnabled: false
  }
}

// Names use the identity's resource ID: principal IDs aren't known until deploy time.
resource apiAcrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(registry.id, apiIdentity.id, roleIds.acrPull)
  scope: registry
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.acrPull)
    principalId: apiIdentity.properties.principalId
    principalType: 'ServicePrincipal' // skips the Graph lookup, which our guest account cannot do
  }
}

// For the sandbox disk image, built from this registry later.
resource sandboxAcrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(registry.id, sandboxIdentity.id, roleIds.acrPull)
  scope: registry
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.acrPull)
    principalId: sandboxIdentity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// The web app only serves static files: this is its one grant.
resource webAcrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(registry.id, webIdentity.id, roleIds.acrPull)
  scope: registry
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.acrPull)
    principalId: webIdentity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// Secrets are set by hand (make api-secrets), never through Bicep.
resource keyVault 'Microsoft.KeyVault/vaults@2026-05-15' = {
  name: keyVaultName
  location: location
  tags: layerTags
  properties: {
    tenantId: tenant().tenantId
    sku: {
      family: 'A'
      name: 'standard'
    }
    enableRbacAuthorization: true
    // Purging needs subscription rights we lack, so purge protection stays off.
    enablePurgeProtection: null
  }
}

resource apiSecretsUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(keyVault.id, apiIdentity.id, roleIds.keyVaultSecretsUser)
  scope: keyVault
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.keyVaultSecretsUser)
    principalId: apiIdentity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource developerSecretsOfficers 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for principalId in developerPrincipalIds: {
    name: guid(keyVault.id, principalId, roleIds.keyVaultSecretsOfficer)
    scope: keyVault
    properties: {
      roleDefinitionId: subscriptionResourceId(
        'Microsoft.Authorization/roleDefinitions',
        roleIds.keyVaultSecretsOfficer
      )
      principalId: principalId
      principalType: 'User'
    }
  }
]

output sandboxIdentityId string = sandboxIdentity.id
output sandboxIdentityPrincipalId string = sandboxIdentity.properties.principalId
output sandboxIdentityClientId string = sandboxIdentity.properties.clientId
output apiIdentityId string = apiIdentity.id
output apiIdentityName string = apiIdentity.name
output apiIdentityPrincipalId string = apiIdentity.properties.principalId
output apiIdentityClientId string = apiIdentity.properties.clientId
output webIdentityId string = webIdentity.id
output registryName string = registry.name
output registryLoginServer string = registry.properties.loginServer
output keyVaultName string = keyVault.name
output keyVaultUri string = keyVault.properties.vaultUri
