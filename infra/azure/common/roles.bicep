// Built-in Azure role definition IDs, by readable name.
// Only roles Structured allows us to assign belong here.

@export()
var roleIds = {
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d' // AcrPull
  keyVaultSecretsOfficer: 'b86a8fe4-44ce-4948-aee5-eccb2c155cd7' // Key Vault Secrets Officer (set secrets)
  keyVaultSecretsUser: '4633458b-17de-408a-b874-0445c86b69e6' // Key Vault Secrets User (read secret values)
  sandboxGroupDataOwner: 'c24cf47c-5077-412d-a19c-45202126392c' // Container Apps SandboxGroup Data Owner
  storageBlobDataContributor: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe' // Storage Blob Data Contributor (includes generateUserDelegationKey)
}
