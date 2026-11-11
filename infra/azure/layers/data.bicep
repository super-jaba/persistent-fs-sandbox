// Layer: data. Deployed into the data resource group (slot-<x>-rg4).
// Holds the storage account for workspace files and the Redis cluster for live
// turn events. The app creates one blob container per workspace at runtime, so
// no containers are declared here.

import { roleIds } from '../common/roles.bicep'
import { redisClusterSettings } from '../common/types.bicep'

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

@description('Azure Managed Redis cluster name (from common/naming.bicep).')
param redisName string

@description('Redis SKU and high availability.')
param redisSettings redisClusterSettings

@description('Entra object IDs (users and managed identities) given full data access to Redis.')
param redisAccessObjectIds string[] = []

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

// Live turn events (one stream per running turn). Not durable state: no
// persistence, and Entra ID is the only way in (access keys are off).
resource redis 'Microsoft.Cache/redisEnterprise@2026-09-01' = {
  name: redisName
  location: location
  tags: layerTags
  sku: {
    name: redisSettings.sku
  }
  properties: {
    minimumTlsVersion: '1.2'
    highAvailability: redisSettings.highAvailability
    // Developers run the API locally; Entra-only auth guards the public endpoint.
    publicNetworkAccess: 'Enabled'
    encryption: {}
  }
}

resource redisDatabase 'Microsoft.Cache/redisEnterprise/databases@2026-09-01' = {
  parent: redis
  name: 'default'
  properties: {
    clientProtocol: 'Encrypted'
    port: 10000
    // One endpoint behind a proxy, so a plain (non-cluster) client works. Cannot be changed later.
    clusteringPolicy: 'EnterpriseCluster'
    // Streams of finished turns carry a TTL, so they are evicted first.
    evictionPolicy: 'VolatileLRU'
    accessKeysAuthentication: 'Disabled'
    persistence: {
      aofEnabled: false
      rdbEnabled: false
    }
  }
}

// Redis data access, not an Azure RBAC role. Only the "default" (full access) policy exists.
resource redisAccess 'Microsoft.Cache/redisEnterprise/databases/accessPolicyAssignments@2026-09-01' = [
  for objectId in redisAccessObjectIds: {
    parent: redisDatabase
    name: replace(objectId, '-', '') // names allow letters and digits only
    properties: {
      accessPolicyName: 'default'
      user: {
        objectId: objectId
      }
    }
  }
]

output workspaceStorageName string = account.name
output workspaceStorageId string = account.id
output workspaceBlobEndpoint string = account.properties.primaryEndpoints.blob
output redisHost string = redis.properties.hostName
output redisPort int = redisDatabase.properties.port
