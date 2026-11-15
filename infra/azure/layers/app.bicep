// Layer: app. Deployed into the app resource group (slot-<x>-rg2).
// Holds the Container Apps environment, the API container app, the manual
// migration job and the web app (the frontend's static build), plus the Log
// Analytics workspace they log to. The workspace
// lives here, not in shared, so the environment reads its key with listKeys()
// instead of passing a secret through module outputs.
//
// The API app and the job exist only once an image is given (apiImage), and the
// web app only once webImage is. make passes the images that are already running,
// so infra deploys never roll an app back.

import { keyVaultEnvSecret } from '../common/types.bicep'

@description('Region for the Container Apps environment, API and migration job. Same region as Postgres (centralus).')
param location string

@description('Region for the Log Analytics workspace. Kept where it was created (eastus): location is immutable and logs are off the request path.')
param logAnalyticsLocation string

@description('Log Analytics workspace name (from common/naming.bicep).')
param logAnalyticsName string

@description('Container Apps environment name (from common/naming.bicep).')
param environmentName string

@description('API container app name (from common/naming.bicep).')
param apiAppName string

@description('Migration job name (from common/naming.bicep).')
param migrateJobName string

@description('Web container app name (from common/naming.bicep).')
param webAppName string

@description('Full API image reference, e.g. "cragentsh123456.azurecr.io/api:abc1234". Empty: create neither the app nor the job.')
param apiImage string = ''

@description('Full web image reference, e.g. "cragentsh123456.azurecr.io/web:abc1234". Empty: no web app.')
param webImage string = ''

@description('Resource ID of the identity the app and job run as (from the shared layer).')
param apiIdentityId string

@description('Name of that identity; it is also the Postgres user name.')
param apiIdentityName string

@description('Client ID of that identity, so DefaultAzureCredential picks it (AZURE_CLIENT_ID).')
param apiIdentityClientId string

@description('Resource ID of the identity the web app pulls its image with (from the shared layer).')
param webIdentityId string

@description('Login server of the registry the images come from.')
param registryLoginServer string

@description('Vault URI (ends with "/") holding the API secrets.')
param keyVaultUri string

@description('API env vars read from Key Vault secrets. Each secret must exist before the app is deployed.')
param keyVaultSecrets keyVaultEnvSecret[]

@description('Origins allowed to call the API from a browser (local dev and the web app).')
param corsOrigins string[]

@description('Postgres server host name.')
param postgresHost string

@description('Postgres database name.')
param postgresDatabase string

@description('Whether the server runs built-in PgBouncer: the API then connects through it (port 6432).')
param postgresPgbouncer bool

@description('Redis host name.')
param redisHost string

@description('Redis port.')
param redisPort int

@description('Workspace storage account name.')
param storageAccountName string

@description('Workspace storage account resource ID.')
param storageAccountId string

@description('Resource group of the sandbox group.')
param sandboxResourceGroup string

@description('Sandbox group name.')
param sandboxGroupName string

@description('Region of the sandbox group.')
param sandboxLocation string

@description('Resource ID of the identity the sandbox group mounts volumes with.')
param sandboxIdentityId string

@description('Disk image id for turn sandboxes; empty uses the public ubuntu image.')
param sandboxDiskImageId string = ''

@description('Tags applied to every resource in this layer.')
param tags object

var layerTags = union(tags, { layer: 'app' })
var deployApi = !empty(apiImage)
var deployWeb = !empty(webImage)

// Entra-only Postgres: the user is the identity's name and the password a token.
// The API goes through PgBouncer when the server has it, so replicas share a few
// server connections; migrations always connect directly, since DDL shouldn't run
// through a transaction pooler.
var databaseUrl = 'postgresql+asyncpg://${apiIdentityName}@${postgresHost}:5432/${postgresDatabase}?ssl=require'
var apiDatabaseUrl = 'postgresql+asyncpg://${apiIdentityName}@${postgresHost}:${postgresPgbouncer ? 6432 : 5432}/${postgresDatabase}?ssl=require'

var registries = [
  {
    server: registryLoginServer
    identity: apiIdentityId
  }
]

var secrets = [
  for s in keyVaultSecrets: {
    name: s.secret
    keyVaultUrl: '${keyVaultUri}secrets/${s.secret}'
    identity: apiIdentityId
  }
]

var secretEnv = [for s in keyVaultSecrets: { name: s.env, secretRef: s.secret }]

var apiEnv = concat(
  [
    { name: 'AZURE_CLIENT_ID', value: apiIdentityClientId }
    { name: 'API_HOST', value: '0.0.0.0' }
    { name: 'API_PORT', value: '8000' }
    // Only the ingress reaches the container, so uvicorn trusts its X-Forwarded-*
    // headers and URLs the API builds (e.g. redirects) keep the https scheme.
    { name: 'FORWARDED_ALLOW_IPS', value: '*' }
    { name: 'API_DEBUG', value: 'false' }
    { name: 'API_LOG_LEVEL', value: 'INFO' }
    { name: 'API_CORS_ORIGINS', value: string(corsOrigins) }
    { name: 'API_DATABASE_URL', value: apiDatabaseUrl }
    { name: 'API_DATABASE_ENTRA_AUTH', value: 'true' }
    { name: 'API_DATABASE_PGBOUNCER', value: string(postgresPgbouncer) }
    { name: 'API_REDIS_URL', value: 'rediss://${redisHost}:${redisPort}' }
    // Access keys are off: the identity signs in with Entra tokens.
    { name: 'API_REDIS_ENTRA_AUTH', value: 'true' }
    // Where sandboxes reach the API (its public ingress, /internal routes).
    { name: 'API_INTERNAL_BASE_URL', value: 'https://${apiAppName}.${environment.properties.defaultDomain}' }
    { name: 'API_AZURE__SUBSCRIPTION_ID', value: subscription().subscriptionId }
    { name: 'API_AZURE__STORAGE_ACCOUNT', value: storageAccountName }
    { name: 'API_AZURE__STORAGE_ACCOUNT_ID', value: storageAccountId }
    { name: 'API_AZURE__SANDBOX_RESOURCE_GROUP', value: sandboxResourceGroup }
    { name: 'API_AZURE__SANDBOX_GROUP', value: sandboxGroupName }
    { name: 'API_AZURE__SANDBOX_REGION', value: sandboxLocation }
    { name: 'API_AZURE__SANDBOX_VOLUME_IDENTITY_ID', value: sandboxIdentityId }
    { name: 'API_AZURE__SANDBOX_DISK_IMAGE_ID', value: sandboxDiskImageId }
  ],
  secretEnv
)

resource logs 'Microsoft.OperationalInsights/workspaces@2025-02-01' = {
  name: logAnalyticsName
  location: logAnalyticsLocation
  tags: layerTags
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: 30
  }
}

resource environment 'Microsoft.App/managedEnvironments@2025-01-01' = {
  name: environmentName
  location: location
  tags: layerTags
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
  }
}

resource api 'Microsoft.App/containerApps@2025-01-01' = if (deployApi) {
  name: apiAppName
  location: location
  tags: layerTags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${apiIdentityId}': {}
    }
  }
  properties: {
    environmentId: environment.id
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 8000
        transport: 'auto'
        allowInsecure: false
      }
      registries: registries
      secrets: secrets
    }
    template: {
      containers: [
        {
          name: 'api'
          image: apiImage
          resources: {
            cpu: json('1.0')
            memory: '2Gi'
          }
          env: apiEnv
          probes: [
            {
              type: 'Liveness'
              httpGet: {
                path: '/health'
                port: 8000
              }
              periodSeconds: 30
            }
            {
              type: 'Readiness'
              httpGet: {
                path: '/health'
                port: 8000
              }
              periodSeconds: 10
            }
          ]
        }
      ]
      scale: {
        // The sweeper and turn launcher run in the API's lifespan: never scale to zero.
        minReplicas: 1
        maxReplicas: 3
      }
    }
  }
}

// Started by `make api-migrate`; runs Alembic as the API identity (a Postgres admin).
resource migrate 'Microsoft.App/jobs@2025-01-01' = if (deployApi) {
  name: migrateJobName
  location: location
  tags: layerTags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${apiIdentityId}': {}
    }
  }
  properties: {
    environmentId: environment.id
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 600
      replicaRetryLimit: 0
      manualTriggerConfig: {
        parallelism: 1
        replicaCompletionCount: 1
      }
      registries: registries
    }
    template: {
      containers: [
        {
          name: 'migrate'
          image: apiImage
          command: ['alembic', 'upgrade', 'head']
          resources: {
            cpu: json('0.5')
            memory: '1Gi'
          }
          // core's own settings (no prefix): see core/_settings.py.
          env: [
            { name: 'AZURE_CLIENT_ID', value: apiIdentityClientId }
            { name: 'DATABASE_URL', value: databaseUrl }
            { name: 'DATABASE_ENTRA_AUTH', value: 'true' }
          ]
        }
      ]
    }
  }
}

// The frontend: nginx serving the Vite build, which calls the API directly (CORS).
resource web 'Microsoft.App/containerApps@2025-01-01' = if (deployWeb) {
  name: webAppName
  location: location
  tags: layerTags
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${webIdentityId}': {}
    }
  }
  properties: {
    environmentId: environment.id
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 8080
        transport: 'auto'
        allowInsecure: false
      }
      registries: [
        {
          server: registryLoginServer
          identity: webIdentityId
        }
      ]
    }
    template: {
      containers: [
        {
          name: 'web'
          image: webImage
          resources: {
            cpu: json('0.25')
            memory: '0.5Gi'
          }
          probes: [
            {
              type: 'Liveness'
              httpGet: {
                path: '/healthz'
                port: 8080
              }
              periodSeconds: 30
            }
            {
              type: 'Readiness'
              httpGet: {
                path: '/healthz'
                port: 8080
              }
              periodSeconds: 10
            }
          ]
        }
      ]
      scale: {
        // One warm replica (billed at the idle rate), so the first load has no cold start.
        minReplicas: 1
        maxReplicas: 2
      }
    }
  }
}

output environmentDomain string = environment.properties.defaultDomain
output apiUrl string = deployApi ? 'https://${api!.properties.configuration.ingress.fqdn}' : ''
output apiAppName string = apiAppName
output migrateJobName string = migrateJobName
output webAppName string = webAppName
output webUrl string = deployWeb ? 'https://${web!.properties.configuration.ingress.fqdn}' : ''
