// Built-in Azure role definition IDs, by readable name.
// Only roles Structured allows us to assign belong here.

@export()
var roleIds = {
  sandboxGroupDataOwner: 'c24cf47c-5077-412d-a19c-45202126392c' // Container Apps SandboxGroup Data Owner
  storageBlobDataContributor: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe' // Storage Blob Data Contributor (includes generateUserDelegationKey)
}
