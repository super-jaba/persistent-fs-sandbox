#!/usr/bin/env bash
# Run the API migration job (alembic upgrade head) and wait for it to finish.
#
#   api_migrate.sh <job> <resource-group> [image]
#
# With an image, the job is switched to it first, so migrations run from the
# image about to be deployed, before the app moves to it. Used by `make api-migrate`.
set -euo pipefail

job=$1
rg=$2
image=${3:-}

if [[ -n $image ]]; then
  echo "Switching $job to $image"
  az containerapp job update --name "$job" --resource-group "$rg" --image "$image" --output none
fi

execution=$(az containerapp job start --name "$job" --resource-group "$rg" --query name --output tsv)
echo "Started $execution"

while true; do
  status=$(az containerapp job execution show --name "$job" --resource-group "$rg" \
    --job-execution-name "$execution" --query properties.status --output tsv)
  case $status in
    Succeeded)
      echo "Migrations applied."
      exit 0
      ;;
    Failed | Degraded | Stopped)
      echo "Migration job $execution ended as $status. Logs:" >&2
      echo "  az containerapp job logs show --name $job --resource-group $rg --execution $execution --container migrate" >&2
      exit 1
      ;;
  esac
  sleep 5
done
