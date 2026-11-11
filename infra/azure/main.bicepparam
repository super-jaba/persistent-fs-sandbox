using 'main.bicep'

// No secrets in this file. It is committed.

param slot = 'h'

// Region limits from Structured's sandbox handout:
//   ACA Sandboxes -> eastus2 only; everything else eastus.
//   Workspace storage sits next to the sandboxes that mount it.
param sharedLocation = 'eastus'
param storageLocation = 'eastus2'
param sandboxLocation = 'eastus2'

// Browsers upload and download workspace files straight to Blob.
param corsOrigins = ['http://localhost:3000']

// Developers running the API locally (user object IDs, not secrets).
param developerPrincipalIds = [
  '836d4e6c-33b7-4f19-9b4c-1f542e0cc3d9' // Pavel Kononov
]

// Sized for the assignment: 6 GB per active session plus headroom, under the
// 8 GB per-container cap. Matches the documented XL tier (4 cores / 8 GiB / 80 GiB).
param sandboxSettings = {
  cpu: '4'
  memory: '8Gi'
  disk: '80Gi'
  timeoutSeconds: 1800
}

param sandboxDataOwnerPrincipalIds = []
