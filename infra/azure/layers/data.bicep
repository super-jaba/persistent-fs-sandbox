// Layer: data. Deployed into the data resource group (slot-<x>-rg4).
// Holds the storage account for workspace files. The app creates one blob
// container per workspace at runtime, so no containers are declared here.

import { roleIds } from '../common/roles.bicep'

@description('Storage account name (from common/naming.bicep).')
param accountName string

@description('Region. Same region as the sandboxes (eastus2).')
param location string

@description('Origins allowed to upload and download blobs directly with signed links, e.g. ["http://localhost:3000"].')
param corsOrigins string[]

@description('Object IDs of managed identities granted Storage Blob Data Contributor on the account (the sandbox identity).')
param blobContributorServicePrincipalIds string[] = []

@description('Object IDs of users granted Storage Blob Data Contributor on the account (developers running the API locally).')
param blobContributorUserIds string[] = []

@description('Tags applied to every resource in this layer.')
param tags object

var layerTags = union(tags, { layer: 'data' })

var blobContributors = concat(
  map(blobContributorServicePrincipalIds, id => { principalId: id, principalType: 'ServicePrincipal' }),
  map(blobContributorUserIds, id => { principalId: id, principalType: 'User' })
)

resource account 'Microsoft.Storage/storageAccounts@2025-06-01' = {
  name: accountName
  location: location
  tags: layerTags
  kind: 'StorageV2'
  sku: {
    name: 'Standard_LRS'
  }
  properties: {
    minimumTlsVersion: 'TLS1_2'
    allowBlobPublicAccess: false
    supportsHttpsTrafficOnly: true
    // Entra ID only: the API, sandboxes and signed links (user delegation SAS)
    // never use the account key.
    allowSharedKeyAccess: false
    defaultToOAuthAuthentication: true
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2025-06-01' = {
  parent: account
  name: 'default'
  properties: {
    deleteRetentionPolicy: {
      enabled: true
      days: 7
    }
    containerDeleteRetentionPolicy: {
      enabled: true
      days: 7
    }
    // Undo for files an agent overwrites.
    isVersioningEnabled: true
    // Browsers upload and download straight to Blob with signed links.
    cors: {
      corsRules: [
        {
          allowedOrigins: corsOrigins
          allowedMethods: ['GET', 'PUT', 'HEAD', 'OPTIONS']
          allowedHeaders: ['*']
          exposedHeaders: ['*']
          maxAgeInSeconds: 3600
        }
      ]
    }
  }
}

// Data-plane access to blobs, including generateUserDelegationKey for signed links.
// Assigned on the account itself, not the resource group, so the grant stays narrow.
resource blobDataContributors 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for c in blobContributors: {
    name: guid(account.id, c.principalId, roleIds.storageBlobDataContributor)
    scope: account
    properties: {
      roleDefinitionId: subscriptionResourceId(
        'Microsoft.Authorization/roleDefinitions',
        roleIds.storageBlobDataContributor
      )
      principalId: c.principalId
      principalType: c.principalType // skips the Graph lookup, which our guest account cannot do
    }
  }
]

output workspaceStorageName string = account.name
output workspaceStorageId string = account.id
output workspaceBlobEndpoint string = account.properties.primaryEndpoints.blob
