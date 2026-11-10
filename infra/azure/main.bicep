// Entry point for the whole platform.
//
// Deployed to the shared resource group (slot-<x>-rg1); each layer below is
// scoped to its own pre-created resource group. Dependencies flow one way and
// are passed as parameters, so this file reads as the wiring diagram.
//
// Layers today:  shared (rg1) -> data (rg4), shared (rg1) -> compute (rg3)
// Planned:       compute (rg3) -> app (rg2)

import { names, project } from 'common/naming.bicep'
import { sandboxGroupSettings } from 'common/types.bicep'

@description('Take-home slot letter, e.g. "h".')
@minLength(1)
@maxLength(1)
param slot string

@description('Region for shared resources (identities). eastus.')
param sharedLocation string

@description('Region for workspace storage. Same region as the sandboxes (eastus2).')
param storageLocation string

@description('Origins allowed to upload and download workspace files straight from Blob, e.g. ["http://localhost:3000"].')
param corsOrigins string[]

@description('Object IDs of developers who run the API locally; granted Storage Blob Data Contributor. Not secrets.')
param developerPrincipalIds string[] = []

@description('Region for the sandbox group. ACA Sandboxes: eastus2 only.')
param sandboxLocation string

@description('Defaults for every sandbox in the group.')
param sandboxSettings sandboxGroupSettings

@description('Managed identities allowed to drive sandboxes. Add the API identity here once it exists.')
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
    blobContributorServicePrincipalIds: [shared.outputs.sandboxIdentityPrincipalId]
    blobContributorUserIds: developerPrincipalIds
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
    dataOwnerPrincipalIds: sandboxDataOwnerPrincipalIds
    groupIdentityId: shared.outputs.sandboxIdentityId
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
