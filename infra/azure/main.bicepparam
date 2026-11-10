using 'main.bicep'

// No secrets in this file. It is committed.

param slot = 'h'

// Region limits from Structured's sandbox handout:
//   ACA Sandboxes -> eastus2 only
param sandboxLocation = 'eastus2'

// Sized for the assignment: 6 GB per active session plus headroom, under the
// 8 GB per-container cap. Matches the documented XL tier (4 cores / 8 GiB / 80 GiB).
param sandboxSettings = {
  cpu: '4'
  memory: '8Gi'
  disk: '80Gi'
  timeoutSeconds: 1800
}

param sandboxDataOwnerPrincipalIds = []
