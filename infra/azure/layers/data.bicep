// Layer: data. Deployed into the data resource group (slot-<x>-rg4).
// Holds the storage account for workspace files, the Redis cluster for live
// turn events and the Postgres server (users, conversations, transcripts). The
// app creates one blob container per workspace at runtime, so no containers are
// declared here.

import { roleIds } from '../common/roles.bicep'
import { postgresServerSettings, redisClusterSettings } from '../common/types.bicep'

@description('Storage account name (from common/naming.bicep).')
param accountName string

@description('Region for workspace storage. Same region as the sandboxes that mount it (eastus2).')
param location string

@description('Origins allowed to upload and download blobs directly with signed links, e.g. ["http://localhost:3000"].')
param corsOrigins string[]

@description('Object IDs of managed identities granted Storage Blob Data Contributor on the account (the sandbox identity).')
param blobContributorServicePrincipalIds string[] = []

@description('Object IDs of users granted Storage Blob Data Contributor on the account (developers running the API locally).')
param blobContributorUserIds string[] = []

@description('Azure Managed Redis cluster name (from common/naming.bicep).')
param redisName string

@description('Region for Redis. Same region as the API, its only client (centralus).')
param redisLocation string

@description('Redis SKU and high availability.')
param redisSettings redisClusterSettings

@description('Entra object IDs (users and managed identities) given full data access to Redis.')
param redisAccessObjectIds string[] = []

@description('Postgres flexible server name (from common/naming.bicep).')
param postgresName string

@description('Region for Postgres. Flexible Server: centralus only.')
param postgresLocation string

@description('Postgres size and version.')
param postgresSettings postgresServerSettings

@description('Entra principal made Postgres admin (the API identity): its object ID and its name, which is also the database user name.')
param postgresAdmin {
  @description('Object ID of the managed identity.')
  objectId: string

  @description('Name of the managed identity; clients sign in with it as the user.')
  principalName: string
}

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
  location: redisLocation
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

// Entra ID only: no password exists. Clients send a token as the password
// (core.infra.database.use_entra_auth).
resource postgres 'Microsoft.DBforPostgreSQL/flexibleServers@2025-08-01' = {
  name: postgresName
  location: postgresLocation
  tags: layerTags
  sku: {
    name: postgresSettings.sku
    tier: postgresSettings.tier
  }
  properties: {
    version: postgresSettings.version
    storage: {
      storageSizeGB: postgresSettings.storageSizeGB
      autoGrow: 'Enabled'
    }
    backup: {
      backupRetentionDays: 7
      geoRedundantBackup: 'Disabled'
    }
    highAvailability: {
      mode: 'Disabled'
    }
    network: {
      publicNetworkAccess: 'Enabled'
    }
    authConfig: {
      activeDirectoryAuth: 'Enabled'
      passwordAuth: 'Disabled'
      tenantId: tenant().tenantId
    }
  }
}

resource postgresDatabase 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2025-08-01' = {
  parent: postgres
  name: 'app'
  properties: {
    charset: 'UTF8'
    collation: 'en_US.utf8'
  }
}

// Admins own the schema (migrations) as well as using it. One admin, so no
// parallel-update conflicts between administrator resources.
resource postgresEntraAdmin 'Microsoft.DBforPostgreSQL/flexibleServers/administrators@2025-08-01' = {
  parent: postgres
  name: postgresAdmin.objectId
  properties: {
    principalType: 'ServicePrincipal'
    principalName: postgresAdmin.principalName
    tenantId: tenant().tenantId
  }
  dependsOn: [postgresDatabase]
}

// Consumption Container Apps have no fixed outbound IP, so allow Azure-hosted
// sources (0.0.0.0 is Azure's marker for that). Entra-only auth is the guard.
resource postgresAllowAzure 'Microsoft.DBforPostgreSQL/flexibleServers/firewallRules@2025-08-01' = {
  parent: postgres
  name: 'AllowAzureServices'
  properties: {
    startIpAddress: '0.0.0.0'
    endIpAddress: '0.0.0.0'
  }
  dependsOn: [postgresEntraAdmin]
}

// Built-in PgBouncer (port 6432) needs General Purpose or Memory Optimized.
var pgbouncer = postgresSettings.pgbouncer && postgresSettings.tier != 'Burstable'

// Server parameters. The guards are server-wide, so they also hold behind
// PgBouncer, which rejects per-connection startup options. Nothing in the app
// needs longer; migrations lift statement_timeout for their own transaction.
var postgresParameters = concat(
  [
    // A stuck transaction can't hold a connection (and its locks) for long.
    { name: 'idle_in_transaction_session_timeout', value: '60000' }
    { name: 'statement_timeout', value: '30000' }
    // Static: applies after a restart (az postgres flexible-server restart).
    { name: 'max_connections', value: string(postgresSettings.maxConnections) }
  ],
  pgbouncer
    ? [
        { name: 'pgbouncer.enabled', value: 'true' }
        // The app keeps nothing across transactions (no session SET, advisory
        // locks or LISTEN), so transaction pooling is safe.
        { name: 'pgbouncer.pool_mode', value: 'transaction' }
        // Server connections per user and database; the server allows far more.
        { name: 'pgbouncer.default_pool_size', value: '100' }
        // PgBouncer client and server connection metrics in Azure Monitor.
        { name: 'metrics.pgbouncer_diagnostics', value: 'on' }
      ]
    : []
)

// One at a time: parallel updates of a server's parameters conflict.
@batchSize(1)
resource postgresConfig 'Microsoft.DBforPostgreSQL/flexibleServers/configurations@2025-08-01' = [
  for p in postgresParameters: {
    parent: postgres
    name: p.name
    properties: {
      value: p.value
      source: 'user-override'
    }
    dependsOn: [postgresAllowAzure]
  }
]

output workspaceStorageName string = account.name
output workspaceStorageId string = account.id
output workspaceBlobEndpoint string = account.properties.primaryEndpoints.blob
output redisHost string = redis.properties.hostName
output redisPort int = redisDatabase.properties.port
output postgresHost string = postgres.properties.fullyQualifiedDomainName
output postgresDatabase string = postgresDatabase.name
@description('Whether built-in PgBouncer is on; clients then connect on port 6432.')
output postgresPgbouncer bool = pgbouncer
