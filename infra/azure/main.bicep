// Entry point for the whole platform.
//
// Deployed to the shared resource group (slot-<x>-rg1); each layer below is
// scoped to its own pre-created resource group. Dependencies flow one way and
// are passed as parameters, so this file reads as the wiring diagram.
//
// Layers today:  compute (rg3)
// Planned:       shared (rg1) -> data (rg4), compute (rg3) -> app (rg2)

import { names, project } from 'common/naming.bicep'
import { sandboxGroupSettings } from 'common/types.bicep'

@description('Take-home slot letter, e.g. "h".')
@minLength(1)
@maxLength(1)
param slot string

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

module compute 'layers/compute.bicep' = {
  name: 'layer-compute'
  scope: resourceGroup(n.resourceGroups.compute)
  params: {
    sandboxGroupName: n.sandboxGroup
    location: sandboxLocation
    settings: sandboxSettings
    dataOwnerPrincipalIds: sandboxDataOwnerPrincipalIds
    tags: tags
  }
}

output sandboxGroupId string = compute.outputs.sandboxGroupId
output sandboxGroupName string = compute.outputs.sandboxGroupName
output sandboxResourceGroup string = n.resourceGroups.compute
output sandboxLocation string = compute.outputs.location
