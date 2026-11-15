// Entry point for the whole platform.
//
// Deployed to the shared resource group (slot-<x>-rg1); each layer below is
// scoped to its own pre-created resource group. Dependencies flow one way and
// are passed as parameters, so this file reads as the wiring diagram.
//
// Layers: shared (rg1) -> data (rg4), shared (rg1) -> compute (rg3),
//         shared + data + compute -> app (rg2)

import { names, project } from 'common/naming.bicep'
import {
  keyVaultEnvSecret
  postgresServerSettings
  redisClusterSettings
  sandboxGroupSettings
} from 'common/types.bicep'

@description('Take-home slot letter, e.g. "h".')
@minLength(1)
@maxLength(1)
param slot string

@description('Region for shared resources (identities, registry, Key Vault). eastus.')
param sharedLocation string

@description('Region for the Container Apps environment, API and migration job. centralus, next to Postgres.')
param appLocation string

@description('Region for the Log Analytics workspace the environment logs to. eastus (where it was created).')
param logAnalyticsLocation string

@description('Region for Postgres. Flexible Server: centralus only.')
param postgresLocation string

@description('Postgres size and version.')
param postgresSettings postgresServerSettings

@description('API image to run, e.g. "<registry>.azurecr.io/api:<sha>". Empty: no app or migration job yet. Passed by make (the running image by default); never set in main.bicepparam.')
param apiImage string = ''

@description('Web image to run, e.g. "<registry>.azurecr.io/web:<sha>". Empty: no web app yet. Passed by make (the running image by default); never set in main.bicepparam.')
param webImage string = ''

@description('Sandbox disk image id the API creates turn sandboxes from (make sandbox-disk-image prints it). Empty: the public ubuntu image. Passed by make (the running value by default); never set in main.bicepparam.')
param sandboxDiskImageId string = ''

@description('API env vars backed by Key Vault secrets (make api-secrets creates them).')
param apiKeyVaultSecrets keyVaultEnvSecret[]

@description('Region for workspace storage. Same region as the sandboxes (eastus2).')
param storageLocation string

@description('Region for Redis. Same region as the API, its only client (centralus).')
param redisLocation string

@description('Browser origins of the frontend: allowed by the API (CORS) and by workspace storage for signed-link uploads and downloads, e.g. ["http://localhost:3000"].')
param corsOrigins string[]

@description('Object IDs of developers who run the API locally; granted Storage Blob Data Contributor. Not secrets.')
param developerPrincipalIds string[] = []

@description('Azure Managed Redis size for live turn events.')
param redisSettings redisClusterSettings

@description('Object IDs of extra managed identities given Redis data access. The API identity and developerPrincipalIds always get it.')
param redisDataPrincipalIds string[] = []

@description('Region for the sandbox group. ACA Sandboxes: eastus2 only.')
param sandboxLocation string

@description('Defaults for every sandbox in the group.')
param sandboxSettings sandboxGroupSettings

@description('Extra managed identities allowed to drive sandboxes. The API identity always is.')
param sandboxDataOwnerPrincipalIds string[] = []

var n = names(slot)

var tags = {
  project: project
  slot: slot
  managedBy: 'bicep'
}

module shared 'layers/shared.bicep' = {
  name: 'layer-shared'
  params: {
    identityName: n.sandboxIdentity
    apiIdentityName: n.apiIdentity
    webIdentityName: n.webIdentity
    registryName: n.registry
    keyVaultName: n.keyVault
    developerPrincipalIds: developerPrincipalIds
    location: sharedLocation
    tags: tags
  }
}

module data 'layers/data.bicep' = {
  name: 'layer-data'
  scope: resourceGroup(n.resourceGroups.data)
  params: {
    accountName: n.workspaceStorage
    location: storageLocation
    corsOrigins: corsOrigins
    blobContributorServicePrincipalIds: [
      shared.outputs.sandboxIdentityPrincipalId
      shared.outputs.apiIdentityPrincipalId
    ]
    blobContributorUserIds: developerPrincipalIds
    redisName: n.redis
    redisLocation: redisLocation
    redisSettings: redisSettings
    redisAccessObjectIds: concat(developerPrincipalIds, [shared.outputs.apiIdentityPrincipalId], redisDataPrincipalIds)
    postgresName: n.postgres
    postgresLocation: postgresLocation
    postgresSettings: postgresSettings
    postgresAdmin: {
      objectId: shared.outputs.apiIdentityPrincipalId
      principalName: shared.outputs.apiIdentityName
    }
    tags: tags
  }
}

module compute 'layers/compute.bicep' = {
  name: 'layer-compute'
  scope: resourceGroup(n.resourceGroups.compute)
  params: {
    sandboxGroupName: n.sandboxGroup
    location: sandboxLocation
    settings: sandboxSettings
    dataOwnerPrincipalIds: concat([shared.outputs.apiIdentityPrincipalId], sandboxDataOwnerPrincipalIds)
    groupIdentityId: shared.outputs.sandboxIdentityId
    tags: tags
  }
}

module app 'layers/app.bicep' = {
  name: 'layer-app'
  scope: resourceGroup(n.resourceGroups.app)
  params: {
    location: appLocation
    logAnalyticsLocation: logAnalyticsLocation
    logAnalyticsName: n.logAnalytics
    environmentName: n.appEnvironment
    apiAppName: n.apiApp
    migrateJobName: n.migrateJob
    webAppName: n.webApp
    apiImage: apiImage
    webImage: webImage
    apiIdentityId: shared.outputs.apiIdentityId
    apiIdentityName: shared.outputs.apiIdentityName
    apiIdentityClientId: shared.outputs.apiIdentityClientId
    webIdentityId: shared.outputs.webIdentityId
    registryLoginServer: shared.outputs.registryLoginServer
    keyVaultUri: shared.outputs.keyVaultUri
    keyVaultSecrets: apiKeyVaultSecrets
    corsOrigins: corsOrigins
    postgresHost: data.outputs.postgresHost
    postgresDatabase: data.outputs.postgresDatabase
    postgresPgbouncer: data.outputs.postgresPgbouncer
    redisHost: data.outputs.redisHost
    redisPort: data.outputs.redisPort
    storageAccountName: data.outputs.workspaceStorageName
    storageAccountId: data.outputs.workspaceStorageId
    sandboxResourceGroup: n.resourceGroups.compute
    sandboxGroupName: compute.outputs.sandboxGroupName
    sandboxLocation: compute.outputs.location
    sandboxIdentityId: shared.outputs.sandboxIdentityId
    sandboxDiskImageId: sandboxDiskImageId
    tags: tags
  }
}

output sandboxGroupId string = compute.outputs.sandboxGroupId
output sandboxGroupName string = compute.outputs.sandboxGroupName
output sandboxResourceGroup string = n.resourceGroups.compute
output sandboxLocation string = compute.outputs.location
output sandboxIdentityId string = shared.outputs.sandboxIdentityId
output workspaceStorageName string = data.outputs.workspaceStorageName
output workspaceStorageId string = data.outputs.workspaceStorageId
output workspaceBlobEndpoint string = data.outputs.workspaceBlobEndpoint
output redisHost string = data.outputs.redisHost
output redisPort int = data.outputs.redisPort
output postgresHost string = data.outputs.postgresHost
output registryName string = shared.outputs.registryName
output registryLoginServer string = shared.outputs.registryLoginServer
output keyVaultName string = shared.outputs.keyVaultName
output appResourceGroup string = n.resourceGroups.app
output apiAppName string = app.outputs.apiAppName
output migrateJobName string = app.outputs.migrateJobName
output apiUrl string = app.outputs.apiUrl
output webAppName string = app.outputs.webAppName
output webUrl string = app.outputs.webUrl
