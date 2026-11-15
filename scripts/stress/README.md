# Stress test (end to end)

N real users, each with its own sandbox, Haiku turns and live SSE stream, against
the deployed API. Throwaway tooling, like `scripts/spikes/`.

## Before a run

- For a baseline, run it first against what is deployed now (B1ms), before
  deploying this branch, so the upgrade can be compared with data.
- Deploy this branch: `make infra-deploy` (Postgres moves to General Purpose, with
  a few minutes of downtime), then `make api-image`, `make api-migrate` and
  `make api-deploy`. Sign in and run one turn in the UI.
- Check the eastus2 sandbox core quota covers 4 × users (200 cores for 50 users),
  and that the Anthropic key's rate limit can serve that many Haiku agents.

## Run

Ramp up in stages and look at the metrics between them:

```sh
uv run --directory backend python -I ../scripts/stress/run.py \
  --api "$(make -s api-url)" --users 10 --ramp 15 --file notes/persistent-agent-take-home.pdf
# then --users 25, then --users 50 --ramp 30 --resume
```

Each run prints launch latency, time to first activity, turn duration and the
longest silence in the stream (p50/p95/max). It also prints HTTP errors by route,
failed users and the UTC window. It writes `out/manifest-<run>.json` and
`out/results-<run>.json`.

```sh
scripts/stress/db_metrics.sh <start> <end>   # the window run.py printed
```

This prints Postgres CPU, memory, connections, failed connections and IOPS per
minute (plus PgBouncer connections, when it is on). It also prints API 5xx
responses, pool timeouts and tracebacks from Log Analytics. Metrics show up one to
two minutes late.

**Pass:**

- every turn `completed`, each with `summary.xlsx`
- no 5xx and no pool timeouts
- `connections_failed` = 0, and `active_connections` well under the server's limit
- DB CPU < 70%

## Clean up (every run)

```sh
python3 scripts/stress/start_cleanup.py scripts/stress/out/manifest-<run>.json
```

This runs `cleanup.py` in Azure as the API identity, which is the only Postgres
login, as a one-off execution of the migration job. For the exact IDs in the
manifest it deletes the workspaces' sandboxes, volumes and containers, the
transcript blobs, and the rows in `session_entries`, `turns`, `conversations`,
`workspaces` and `users`. The output is in the job logs, and the script prints the
command to read them.
