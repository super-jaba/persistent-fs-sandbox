#!/usr/bin/env bash
# Postgres, PgBouncer and API error metrics for a stress run's window, per minute.
#
#   scripts/stress/db_metrics.sh <start> <end>     (UTC, e.g. 2026-11-14T10:00:00Z)
#
# run.py prints the window. Metrics land in Azure Monitor a minute or two late.
# Env: DATA_RG (slot-h-rg4), APP_RG (slot-h-rg2), API_APP, LOG_WORKSPACE.
set -euo pipefail

start=$1
end=$2
data_rg=${DATA_RG:-slot-h-rg4}
app_rg=${APP_RG:-slot-h-rg2}
api_app=${API_APP:-ca-agents-api-h-cus}
log_workspace=${LOG_WORKSPACE:-log-agents-h}

server=$(az postgres flexible-server list --resource-group "$data_rg" --query "[0].id" -o tsv)
echo "Server: ${server##*/}   window: $start .. $end"

# Server, then PgBouncer (needs metrics.pgbouncer_diagnostics=on). One call each,
# so a metric the tier lacks doesn't hide the others.
for metric in cpu_percent memory_percent active_connections connections_failed \
  disk_iops_consumed_percentage write_iops \
  client_connections_active client_connections_waiting \
  server_connections_active server_connections_idle; do
  echo
  echo "== $metric (per minute: max / average)"
  az monitor metrics list --resource "$server" --metric "$metric" \
    --start-time "$start" --end-time "$end" --interval PT1M --aggregation Maximum Average \
    --query "value[0].timeseries[0].data[?maximum!=null].[timeStamp, maximum, average]" -o tsv \
    2>/dev/null | awk '{ printf "  %s  %10.1f  %10.1f\n", substr($1, 12, 5), $2, $3 }' \
    || echo "  (not available)"
done

workspace_id=$(az monitor log-analytics workspace show --resource-group "$app_rg" \
  --workspace-name "$log_workspace" --query customerId -o tsv)
echo
echo "== API errors per minute (5xx responses, pool timeouts, tracebacks)"
az monitor log-analytics query --workspace "$workspace_id" --timespan "$start/$end" -o table \
  --analytics-query "
ContainerAppConsoleLogs_CL
| where ContainerAppName_s == '$api_app'
| extend kind = case(
    Log_s matches regex @'\" 5[0-9][0-9]', 'http_5xx',
    Log_s has 'QueuePool' or Log_s has 'TimeoutError', 'pool_timeout',
    Log_s has 'Traceback', 'traceback',
    '')
| where kind != ''
| summarize count() by minute = bin(TimeGenerated, 1m), kind
| order by minute asc"
