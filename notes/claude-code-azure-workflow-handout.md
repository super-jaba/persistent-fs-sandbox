# Running Azure with Claude Code

**A field handout from the Structured engineering team**

This is how a small team operates a FastAPI API plus a fleet of background workers on Azure Container Apps, with Claude Code doing the deploys, the log reading, and the infra changes. Everything here is drawn from our live monorepo and CI. Only publicly available tools are referenced; our internal skills and scripts are described as patterns you can copy, not as things you can install.

Section 0 is specific to your take-home sandbox. The rest is how we work.

---

## 0. Your take-home sandbox: what you get, what works, what you cannot do

Your slot letter `<x>` is in the first message of your Slack channel.

### What you get

- Five resource groups: `slot-<x>-rg1` to `slot-<x>-rg5`. You are Contributor on them. Build everything inside them.
- $500 of Azure spend, counted from the day you got access.
- You can give managed identities you create these roles on your groups: Reader, Contributor, Storage Blob / Queue / Table Data Reader or Contributor, Key Vault Secrets User or Officer, AcrPull, AcrPush, Monitoring Reader, Monitoring Metrics Publisher, Container Apps SandboxGroup Data Owner.
- Regions: eastus, eastus2, centralus. Your groups are in eastus, but resources inside them can be in any of the three.

### Check your spend

Your Contributor role lets you read Cost Management on each of your groups. The portal shows one group at a time (group → Cost Management → Cost analysis), so use this script to get the total of all five from the CLI. It finds your start date from your role assignment. Cost data runs 8–24 hours behind, and our $500 check reads the same data hourly, so the two numbers can differ by a few dollars.

```bash
bash slot-spend.sh <x>               # <x> = your slot letter
bash slot-spend.sh <x> 2026-10-23    # or give the start date yourself
```

```bash
#!/usr/bin/env bash
# Azure spend for your take-home slot, per resource group and in total.
# Usage: bash slot-spend.sh <slot letter> [start date yyyy-mm-dd]
# The start date defaults to the day you got access. Cost data runs 8-24 hours behind.
set -euo pipefail
X=${1:?usage: bash slot-spend.sh <slot letter> [yyyy-mm-dd]}
ARM="https://management.azure.com/subscriptions/24aa1a7a-c83d-488a-9e21-6efffa59771f/resourceGroups"

SINCE=${2:-$(az rest --url "$ARM/slot-$X-rg1/providers/Microsoft.Authorization/roleAssignments?api-version=2022-04-01&\$filter=atScope()" \
  --query "min(value[?ends_with(properties.scope, 'slot-$X-rg1') && properties.principalType=='User'].properties.createdOn)" -o tsv | cut -c1-10)}
[ -n "$SINCE" ] || { echo "Could not find your start date. Pass it: bash slot-spend.sh $X yyyy-mm-dd" >&2; exit 1; }

BODY="{\"type\":\"ActualCost\",\"timeframe\":\"Custom\",\"timePeriod\":{\"from\":\"${SINCE}T00:00:00Z\",\"to\":\"$(date -u +%Y-%m-%dT%H:%M:%SZ)\"},\"dataset\":{\"granularity\":\"None\",\"aggregation\":{\"cost\":{\"name\":\"Cost\",\"function\":\"Sum\"}}}}"
echo "Azure spend for slot $X since $SINCE (USD, data runs 8-24 h behind):"
total=0; failed=0
for n in 1 2 3 4 5; do
  rg="slot-$X-rg$n"; c=""; ok=0
  for try in 1 2 3; do  # Cost Management allows only a few queries a minute; wait and retry on 429
    if c=$(az rest --method post --url "$ARM/$rg/providers/Microsoft.CostManagement/query?api-version=2023-11-01" \
        --body "$BODY" --query "properties.rows[0][0]" -o tsv 2>/dev/null); then ok=1; break; fi
    sleep 20
  done
  if [ "$ok" = 1 ]; then
    printf "  %-12s %10.2f\n" "$rg" "${c:-0}"
    total=$(awk -v a="$total" -v b="${c:-0}" 'BEGIN { printf "%.4f", a + b }')
  else
    printf "  %-12s %10s\n" "$rg" "FAILED"; failed=1
  fi
done
printf "  %-12s %10.2f of 500\n" "total" "$total"
[ "$failed" = 0 ] || { echo "One or more queries failed, so the total is too low. Run again in a minute." >&2; exit 1; }
```

### What we tested in a group like yours

- Container Apps (environments, apps, jobs, session pools): eastus. A new environment can take up to 20 minutes.
- ACA Sandboxes (sandboxGroups): eastus2 only.
- VMs and AKS node pools, sizes D2 / D4 / D8 only: v4 family in eastus (for example `Standard_D2s_v4`), v6 family in eastus2 and centralus (for example `Standard_D2s_v6`).
- Postgres Flexible Server: centralus only.
- Cosmos DB: eastus2 (eastus was out of capacity).
- Azure Cache for Redis: eastus. Creation takes about 25 minutes.
- Azure SQL, Storage (Blob, Files, Queues, Tables), Service Bus, Key Vault, App Service, Container Instances: eastus.

Other services that are not on the blocked list below should work. If something is blocked, tell us and we will look at it.

### What you cannot do

- Create resource groups, or see other candidates' groups.
- Change subscription settings, policies, or role assignments outside your groups.
- Register resource providers. If you get `MissingSubscriptionRegistration`, tell us; we register it in minutes.
- Use GPUs, other VM sizes, or other regions.
- Create these services: Azure OpenAI / Cognitive Services, Azure Machine Learning, Databricks, HDInsight, Synapse, Data Explorer (Kusto), Batch, Fabric, Power BI Embedded, Analysis Services, NetApp Files, Load Testing, Azure VMware Solution, Quantum.
- Assign roles that are not in the list above.

---

## 1. The one idea behind everything

**The repository is the agent's operating manual.** Every rule, gotcha, resource name, and procedure that a new engineer would need lives in the repo, in a form Claude Code loads automatically. If it is only in someone's head or a Slack thread, the agent will get it wrong, and so will the next human.

Three places carry this knowledge:

| Layer | Loaded when | Holds |
|---|---|---|
| `CLAUDE.md` (root + per-subsystem) | Every session, always | Non-negotiable principles, architecture landmarks, "don't conflate these two things" notes, change-safety rules |
| `.claude/skills/<name>/SKILL.md` | On demand, by name or by file-path match | Step-by-step procedures: how to add a worker, how to read prod logs, how to write a new check |
| `notes/` | When a human or agent points at them | Design docs, incident write-ups, handoff notes, plans, all with dates in the filename |

The rest of this document covers how we set up Claude Code to carry that knowledge, then the Azure and CI shape it operates.

---

## 2. CLAUDE.md: what goes in, what stays out

Our root `CLAUDE.md` is about 40 KB. Subsystems that are big enough get their own (`backend/CLAUDE.md`, `backend/docker/CLAUDE.md`, `revit-plugin/CLAUDE.md`, one per major pipeline). Claude Code merges them by directory. We also keep an `AGENTS.md` for non-Claude agents with the same content in a more generic shape.

### Patterns that earned their place

**Open with non-negotiable principles.** The first section is short, bolded rules the agent must never trade away:

> *Never compromise on quality.* When a solution has a known accuracy tradeoff, do not ship it. Flag the tradeoff before implementing.
>
> *When testing production behavior, import the production module.* Never re-type a prompt, schema, or timeout in a test script. Copy-paste drifts the moment production changes.

**Write the "two things with the same name" notes.** Our biggest source of agent confusion was ambiguity, not ignorance. We have two document agents, two comparison features, and two meanings of "MCP server". Each gets a heading that says *don't conflate these*, then a table of which is which. Example:

> **Two kinds of "MCP server" — don't conflate them.**
> 1. The remote HTTP server we publish, mounted at `/mcp/v1/chat` in the API container. Clients register it in `.mcp.json`.
> 2. In-process SDK servers built per agent run in Python. Recorded in no config file. A tool named `mcp__<server>__<tool>` in a transcript is always one of these.

**Encode incidents as rules, with dates.** When something bit us, the rule goes in with the date and one sentence of why. Dated rules survive review because a reader can judge whether the risk still exists.

> Promotions must merge as true merge commits, never squash. Squashing collapses them into one parentless commit so `merge-base` never advances and the reverse back-sync becomes a 500-file monster (this bricked PR #1691; root-caused 2026-06-22).

**Point, don't copy.** Anything that changes often lives in one script or file, and `CLAUDE.md` points at it:

> Local dev needs ~10 terminals. Run `backend/scripts/start_local.sh` to print the canonical commands. The script is the single source of truth; CLAUDE.md does not list them.

**Name the shortcut, then forbid it.** Agents will find bypasses. Say out loud that they exist and that they are off-limits:

> Only one named human may bypass the PR test gate, and only for a genuine production emergency. Claude must never propose, request, or use the bypass as a shortcut for a red gate. When the gate is red, fix the failing test.

**Add a "Change Safety" section.** Ours is a numbered list of mechanical guards: stash untracked work before any destructive git op; keep ORM and schema in sync; never swallow API errors in the frontend; smoke-test the listed endpoints before merge. Numbered so PR reviews can cite "rule 7".

### What we keep out

- Anything the code already says (file trees, function signatures).
- Lists that rot. Our per-pattern skills used to carry "existing examples" tables. They drifted within weeks. Now each points at a `grep` that lists live examples.
- Secrets, URLs with embedded keys, per-person config. Those go in gitignored files and `~/.zshenv`.

---

## 3. Skills: procedures the agent can load on demand

A skill is a directory `.claude/skills/<name>/` with a `SKILL.md`. The frontmatter tells Claude Code when to surface it:

```yaml
---
name: create-worker
description: Create a new queue-processing worker using BaseWorker and BaseQueueService
user_invocable: true
paths:
  - "backend/app/workers/**"
---
```

`paths` means the skill is offered automatically when the agent touches matching files. `user_invocable` means `/create-worker` works as a slash command. We have about 30 repo skills. They fall into four kinds.

### 3.1 Authoring recipes: a router plus thin leaves

We have seven ways to build a QA/QC check. Instead of one giant skill, there is a **router skill** that holds all shared conventions and a decision table, and **seven thin leaf skills** that hold only what is unique to each pattern. The router says explicitly:

> The per-pattern skills are deliberately thin. They cover only what is unique to that pattern and defer everything shared back here. Don't reintroduce per-pattern copies of the shared rules.

This shape keeps the shared rules in one place and makes each leaf a two-minute read.

### 3.2 Infrastructure reference: the Azure skill

Our most-used skill is a reference sheet for Azure. It holds, per environment: resource group, every Container App and Container Apps Job by name, the managed environment, database, Redis, storage account, Log Analytics workspace. Then a "Common Commands" section with copy-paste `az` recipes for logs, restarts, env vars, scaling, and CI-runner care.

The rule that makes it valuable: **when a command is unreliable, say so and give the alternative.**

> The `az containerapp job logs show` command is unreliable (max 300 lines, requires a replica name, often returns "No replicas found"). Always use Log Analytics KQL instead.

Then it gives the KQL template with the tips learned the hard way: always pass `--timespan`, filter the noisy log line that is 80% of volume, expect a 5–15 minute ingestion delay.

### 3.3 Verification skills: choose the target first

Our browser-testing skill opens with a decision rule that the agent runs before doing anything, because testing the wrong environment is the most common way an agent "confirms" a fix that never deployed:

```
HEAD ancestor of origin/staging   → test on staging   (merged → deployed)
HEAD ancestor of origin/dev       → test on dev       (merged → deployed)
else                              → test locally
```

It also states the non-obvious fact that an **open PR deploys nothing**. Only the merge commit's push event triggers the deploy workflow.

### 3.4 Lifecycle skills: rules that must not wait for a skill to load

Some rules are so dangerous that we put them in `CLAUDE.md` *and* the skill. Example from check retirement: three prohibitions in `CLAUDE.md` under the heading "must not wait for a skill to load", including "hard-delete cascade-deletes all history; default to retire-and-orphan; only hard-delete on explicit approval."

### 3.5 The compounding rule

The sentence in `CLAUDE.md` that made skills work:

> Whenever you learn something new about how to write checks — a convention, a gotcha, a pattern that works well — update the relevant `SKILL.md` so the knowledge is preserved. The skills are the source of truth.

The agent updates its own manual. Reviewers see the skill diff in the PR alongside the code.

### 3.6 Turning skills off

Per-machine `.claude/settings.local.json` (gitignored) has a `skillOverrides` map. Engineers turn off skills that don't match their work so the agent's menu stays short.

---

## 4. Hooks: two guards that matter

### 4.1 A `PreToolUse` hook that injects context

Committed in `.claude/settings.json`. When the agent runs a search tool, the hook checks whether a pre-built knowledge summary exists for the subsystem and, if so, tells the agent to read the summary first:

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Glob|Grep",
        "hooks": [
          {
            "type": "command",
            "command": "[ -f path/to/GRAPH_REPORT.md ] && echo '{\"hookSpecificOutput\":{\"hookEventName\":\"PreToolUse\",\"additionalContext\":\"A knowledge-graph summary exists at path/to/GRAPH_REPORT.md. Read it before searching raw files.\"}}' || true"
          }
        ]
      }
    ]
  }
}
```

Cheap, no external dependency, and it steers the agent toward the map before the territory.

### 4.2 A git `pre-push` hook against the stale-base push

This is the load-bearing one. Agents, when a push is rejected, escalate to `--force`. Ours did, once, and silently reverted four commits on staging. The hook at `scripts/git-hooks/pre-push` refuses any push to a protected branch whose HEAD is not a strict descendant of the remote ref, and prints exactly what to do instead:

```
PUSH BLOCKED: origin/staging has commits not reachable from your branch.
Pushing now would either be rejected or, if forced, silently revert those commits.

To fix:
  git fetch origin staging
  git rebase origin/staging
  # resolve any conflicts, then retry the push
```

It is installed by `frontend/package.json`'s `prepare` script (`git config core.hooksPath scripts/git-hooks`), so `npm install` wires it. The written workflow doc adds: **if a push is rejected, that is the system working correctly.**

---

### 4.3 Permission mode: run unattended by default

We do not click "allow" on every tool call. Engineers set a default permission mode in `~/.claude/settings.json` and let the agent run:

```json
{
  "permissions": { "defaultMode": "bypassPermissions" },
  "skipDangerousModePermissionPrompt": true
}
```

Either of these is fine on our team:

| Mode | What it does | When we pick it |
|---|---|---|
| `bypassPermissions` | No prompts at all. Every tool call runs. | Long autonomous sessions on a feature branch; overnight runs; anything on a machine with nothing irreplaceable outside git |
| `auto` | Claude Code approves routine calls itself and only stops for the ones it judges risky | Sessions where you are half-watching and want a tap on the shoulder for destructive or outward-facing actions |

The reason this is safe is everything else in this handout, not the mode itself. The pre-push hook and branch protection stop bad pushes. The manifest stops hand-edits to live infra. `CLAUDE.md` names the shortcuts and forbids them. Deploys go through CI, never `az containerapp update --image` from a laptop; the agent's own `az` calls are reads, restarts, scaling, env vars, and logs. With those guards in place, a prompt on every `grep` is friction with no safety value.

Two habits that go with it:

- **Prod-touching one-off scripts still ask a human.** `CLAUDE.md` says explicitly: hotfix migrations against prod run "after explicit user approval." The agent asks in chat before it runs them, regardless of permission mode.
- **Keep secrets out of the repo tree.** Bypass mode means the agent can `cat` anything. Keys live in `~/.zshenv` and gitignored files, never in tracked config.

---

## 5. MCP: point Claude Code at your own product

Our backend exposes an HTTP MCP server so an engineer in Claude Code can drive the real product chat agent against any environment: list projects, ask a question of a project, pull a session trace. This is how we reproduce chat bugs and smoke chat changes, because it runs the exact same server path the UI uses.

### The committed config

`.mcp.json` is tracked. It holds URLs and `${ENV_VAR}` placeholders only:

```json
{
  "mcpServers": {
    "staging_document_chat": {
      "type": "http",
      "url": "https://<staging-api-host>/mcp/v1/chat/",
      "headers": { "X-API-Key": "${MCP_STAGING_API_KEY}" }
    },
    "dev_document_chat": {
      "type": "http",
      "url": "https://<dev-api-host>/mcp/v1/chat/",
      "headers": { "X-API-Key": "${MCP_DEV_API_KEY}" }
    }
  }
}
```

### Per-person setup, documented next to the file

`MCP_SETUP.md` sits beside `.mcp.json` and explains the four things people get wrong:

1. **Keys are per-user, per-environment, hashed server-side.** Each person mints their own in the product's admin page. The raw key is shown once.
2. **Put keys in `~/.zshenv`, not `~/.zshrc`.** GUI-launched Claude Code does not source `.zshrc`.
3. **Fully restart Claude Code.** `/mcp` reconnect does not reload `.mcp.json` or env vars.
4. **Prod is not in the committed file.** Anyone who needs it adds it to their own scope with `claude mcp add --scope local ...`, which lands in the gitignored `~/.claude.json`.

It also has a symptom table. The most useful row: an `HTTP 404 ... OAuth ... ZodError` from the MCP client means an *empty* key was sent, the server returned 401, and the SDK fell back to OAuth discovery. Fix the env var; restart.

---

## 6. The Azure shape

### 6.1 One resource group per environment

| Env | Resource group | Deploys on |
|---|---|---|
| dev | `dev` | merge to `dev` |
| staging | `staging` | merge to `staging` |
| production | `core` | merge to `main` |

Each has: one **Container App** for the API, several **Container Apps Jobs** for workers, one **Managed Environment**, PostgreSQL Flexible Server behind PgBouncer, Redis, a Storage Account, and its own Log Analytics workspace. Names differ only by suffix (`-dev`, `-staging`, none for prod). One shared Container Registry.

### 6.2 Workers: Container Apps Jobs, event-triggered by Storage Queues

The API enqueues a message. KEDA sees the queue depth and starts a job execution. The container dequeues one message, processes it, exits. Locally the same worker class polls Redis with `BRPOP` in a loop. The `ENVIRONMENT` env var selects the queue backend; the `process()` method is identical in both.

A base class pair (`BaseQueueService`, `BaseWorker`) removes about 90% of the boilerplate, so adding a worker is: one queue service file, one worker file, one manifest entry.

### 6.3 The worker fleet is a manifest, not a workflow

`infra/workers/workers.json` declares every worker: queue names, CPU, memory, timeouts, KEDA scale bounds, env overlays, per-environment overrides. A Python script renders it into one Bicep deployment and applies it on **every** backend deploy.

Two consequences we lean on:

- **Workers inherit the API app's env and secrets at deploy time.** They cannot drift from API config.
- **Hand edits to live jobs are overwritten on the next deploy.** If you want a change, change the manifest. The manifest's own header comment says so.

Low-traffic queues are consolidated into one `task-worker` job with one KEDA rule per queue. One execution pulls one message from whichever queue has work. Adding a queue is one manifest line.

### 6.4 Two Dockerfiles, content-hashed base

`Dockerfile.base` = system deps + Python deps. `Dockerfile` = app source on top. The base tag is a hash of `pyproject.toml` + `uv.lock` + `Dockerfile.base`. The deploy workflow checks whether that tag already exists in the registry and skips the heavy build when it does. Routine app pushes build in seconds on a warm runner.

The heavy base build runs in **ACR Tasks** (server-side in the registry's datacenter), not on the CI runner. A local build of it once filled the runner's disk and wedged the box.

### 6.5 Migrations apply at container startup

Numbered SQL files in `migrations/`. The API container's entrypoint applies any not yet in the `applied_migrations` table, under an advisory lock, before starting the server. Workers never run migrations. Pushing a migration to `staging` is enough to apply it.

The failure mode this creates: a bad migration crash-loops the new revision. Two defenses:

1. A **migration gate** job in the PR test workflow replays new migrations against a real Postgres container loaded with a baseline schema. Fails the PR, not the deploy.
2. The post-deploy **revision health check** distinguishes crash from slow start, dumps the last 80 console lines inline, and if it sees `No space left on device` prints a loud note that ENOSPC usually *masks* the real startup failure and lists migration files changed since the last green deploy.

### 6.6 Self-hosted CI runner in the same region

An always-on VM in the staging resource group runs the GitHub Actions runner with Docker cache kept warm. Base image stays in `/var/lib/docker`; routine pushes take about 8 seconds to build instead of about 5 minutes. Managed identity has `AcrPull` + `AcrPush`. Paid hosted runners remain as a one-line `runs-on` fallback and still run prod deploys and the PR gate.

Things that bit us, now in the workflow as comments:

- **Azure CLI's token cache is not concurrency-safe.** Parallel `az` calls in one job, or parallel jobs on one runner, corrupt `~/.azure/msal_token_cache.json` and fail with "Could not retrieve credential from local cache for service principal". Each job sets `AZURE_CONFIG_DIR: /tmp/azure-${{ github.run_id }}-${{ github.run_attempt }}-${{ github.job }}`, and each backgrounded `az` call gets its own copy of that dir. Wait per PID afterward; plain `wait` only reports the last job's status.
- **Disk hygiene runs `if: always()`** at the end of every job, and a pre-build reclaim step runs at the start, because an ENOSPC crash kills the runner agent before cleanup can run.
- **Never `docker system prune -a`** on the runner. It wipes the prewarmed base and every push re-pulls it.

### 6.7 Deploy workflow patterns worth copying

- **Concurrency policy differs by env.** Staging: `cancel-in-progress: true` (latest push wins, cancelled migrations are safe because they are idempotent). Production: `cancel-in-progress: false` (every push to `main` is a deliberate promotion and must deploy).
- **Path detection diffs the full push range** (`github.event.before..github.sha`), not `HEAD~1`. A rebase-and-merge of N commits makes `HEAD~1` the wrong parent. If `before` cannot be resolved, over-trigger; a false deploy is cheap, a silently skipped one is not.
- **`cd "$GITHUB_WORKSPACE"` before pathspec diffs** when the workflow default `working-directory` is a subfolder. Otherwise `backend/foo` resolves to `backend/backend/foo` and never matches.
- **Post-deploy smoke tests are real gates.** They were `continue-on-error: true` until an outage proved that signals in logs are signals nobody reads.
- **Path-filtered workflows.** Backend and frontend deploy independently; a docs-only change deploys nothing.

---

### 6.8 Restart, env vars, scale: the commands the agent runs

```bash
# revisions
az containerapp revision list -n <app> -g <rg> -o table
az containerapp revision restart -n <app> -g <rg> --revision <name>

# env vars
az containerapp show -n <app> -g <rg> --query "properties.template.containers[0].env" -o table
az containerapp update -n <app> -g <rg> --set-env-vars "KEY=value"
az containerapp job update -n <job> -g <rg> --set-env-vars "KEY=value"   # overwritten by next fleet deploy

# read a secret the app already holds
az containerapp secret show -g <rg> -n <app> --secret-name <name> --query value -o tsv

# scale to zero and back (quick restart)
az containerapp update -n <app> -g <rg> --min-replicas 0 --max-replicas 0
az containerapp update -n <app> -g <rg> --min-replicas 1 --max-replicas 10

# worker executions
az containerapp job execution list -n <job> -g <rg> -o table | head -20
```

Rule for the agent, stated in the skill: **prod (`-g core`) and staging (`-g staging`) have near-identical resource names.** Say which one before any write.

### 6.9 Secrets: one source of truth in the Container App

The API Container App holds the secrets. Everything else reads from it.

- **Workers** inherit them at fleet-deploy time (6.3).
- **Scheduled GitHub Actions** pull a key at runtime instead of duplicating it as a repo secret:

```yaml
- uses: azure/login@v2
  with: { creds: "${{ secrets.AZURE_CREDENTIALS }}" }
- run: |
    KEY=$(az containerapp secret show -g core -n <app> --secret-name anthropic-api-key --query value -o tsv)
    echo "::add-mask::$KEY"
    echo "ANTHROPIC_API_KEY=$KEY" >> "$GITHUB_ENV"
```

- **Engineers' one-off scripts** read `PROD_*` env vars that runtime code never touches. `CLAUDE.md` says these run only after explicit approval in chat.
- **Env vars are re-asserted every deploy.** `FRONTEND_URL`, `RELEASE_SHA`, and feature flags go through `--set-env-vars` on each `az containerapp update`, so a hand edit never survives and the workflow file is the record.

### 6.10 Ad-hoc database access from the agent

Direct `asyncpg`, not the ORM, for one-off queries. Azure SSL plus PgBouncer means two settings the agent must get right every time, so they live in `CLAUDE.md`:

```python
asyncpg.connect(host=..., port=6432, user=..., password=..., database=...,
                ssl="require", statement_cache_size=0)   # PgBouncer requires 0
```

Passwords with `$` or `!` go through explicit connect args, never a URL. Redis in prod is SSL on 6380. Create the script, run it, delete it.

### 6.11 The post-deploy revision check, in detail

After `az containerapp update`, poll up to 240s (image pull plus cold start routinely takes 3–4 minutes):

```bash
LATEST=$(az containerapp revision list -n "$APP" -g "$RG" \
  --query "sort_by([], &properties.createdTime)[-1].name" -o tsv)
STATUS=$(az containerapp revision show -n "$APP" -g "$RG" --revision "$LATEST" \
  --query properties.runningState -o tsv)
```

| State | Meaning | Action |
|---|---|---|
| `Running`, `RunningAtMaxScale` | healthy | exit 0 |
| `ActivationFailed`, `Failed`, `Degraded` | **crash** | dump last 80 console lines + system events inline; exit 1 |
| still `Activating` at budget | **timeout**, not a crash | say so; dump logs; exit 1 |

ACA reports `ActivationFailed` for the typical crash. An early version checked only `Failed` and missed it. If the console dump contains `No space left on device`, print that ENOSPC usually *masks* the real failure and list `migrations/` files changed since the last green run of this workflow. Wrap every `az` call in the loop so a transient CLI crash counts as a skipped poll, not a failed verify.

### 6.12 Storage lifecycle and cost

- Blob lifecycle policies are checked in as JSON under `infra/` and applied with `az storage account management-policy create --policy @file.json`. Agent scratch blobs and temp exports expire; source documents do not.
- Budgets with alerts at 25/50/75/90/100% and forecast, emailed to the team.
- Cost data lags 8–24 hours. Read spend from Cost Management on the subscription, never the invoice.

---

## 7. Observability an agent can actually use

### 7.1 KQL over Log Analytics, not `az ... logs show`

For Container Apps Jobs, the CLI log command is unreliable. The pattern that works, kept in the Azure skill:

```bash
# 1. find the execution suffix
az containerapp job execution list -n <job-name> -g <rg> -o table | head

# 2. query the env's workspace
az monitor log-analytics query -w <workspace-id> --timespan PT3H -o json \
  --analytics-query "ContainerAppConsoleLogs_CL
    | where TimeGenerated > ago(3h)
    | where ContainerGroupName_s contains '<execution-suffix>'
    | where Log_s contains 'ERROR' or Log_s contains 'Traceback'
    | project TimeGenerated, Log_s, Stream_s
    | order by TimeGenerated asc"
```

Rules: always pass `--timespan`; each env has its own workspace ID (the skill lists them and shows how to re-derive one); expect a 5–15 minute lag; filter out your noisiest log line.

### 7.2 A scheduled error-triage agent

A GitHub Action runs hourly during working hours:

1. Query PostHog error tracking for issues with exceptions in the last two hours.
2. Drop anything matching `suppressions.yaml` (regex + reason). This is the cost control.
3. Check the status pages of the LLM providers. If a provider is degraded and the error is LLM-related, log it to a rolling issue and do not "fix" it.
4. One capped Claude call per surviving issue: `real-bug` / `upstream-provider` / `noise` / `needs-human`.
5. For real bugs, file a GitHub issue with root cause, suggested fix, stack, recent commits, **assigned to the last committer on the implicated file** via `git blame`. Fall back to the whole team if the path doesn't resolve.

Dedup is a `(ph:<issue-id>)` token in the issue title, found by GitHub search. No external state store. Manual runs default to dry-run so a curious click files nothing. The Anthropic key is read at runtime from the prod Container App secret, so there is one source of truth for it.

---

## 8. Adoption checklist

If you are starting from zero, do these in order. Each one paid for itself within a week.

1. **Write a root `CLAUDE.md`** with three sections: non-negotiable principles, "don't conflate" notes, change-safety rules. Include the prod-vs-staging resource-group warning and the "ask before prod writes" rule.
2. **Write the Azure reference skill.** Resource tables per env, Log Analytics workspace IDs, the five `az` commands you run most, the KQL template. Add the rule "update this skill when you learn something."
3. **Set `defaultMode`** to `bypassPermissions` or `auto` in `~/.claude/settings.json` so the agent runs `az` reads and restarts without prompts. Keep image deploys behind CI.
4. **Move worker jobs into a manifest** applied from the deploy workflow. Stop editing live jobs by hand.
5. **Split the Dockerfile**, hash the base tag, skip the base build when the tag exists in ACR, build the heavy base with ACR Tasks.
6. **Apply migrations at container startup**, add the PR-time migration gate against real Postgres, and make the post-deploy revision check dump logs and name the failure mode.
7. **Per-job `AZURE_CONFIG_DIR`** in every workflow that runs `az` in parallel.
8. **Commit `.mcp.json` with placeholders** if your product has an API the agent should drive against dev and staging. Write the setup doc beside it.
9. **Self-host a runner in-region** once image builds are your long pole.
10. **Schedule the error-triage agent** with dry-run on by default. Have it pull its API key from the Container App secret.

---

## Appendix A: `SKILL.md` skeleton

```markdown
---
name: <kebab-name>
description: <one sentence: when to use this, in words the agent will match on>
argument-hint: "<what to pass after the slash command>"
paths:
  - "<glob that should auto-surface this skill>"
---

# <Title>

## When to invoke
- <trigger phrases and situations>

## Decision rule (do this first)
<the one check that prevents the most common mistake>

## Procedure
1. ...
2. ...

## Gotchas
- <dated, one sentence of why each>

## Live examples
Run: `grep -rl <marker> <dir>`   (never a hardcoded list)
```

## Appendix B: Worker manifest entry shape

```json
{
  "key": "page-worker",
  "workerMode": "page-worker",
  "queues": ["page-jobs"],
  "env": { "SOME_FLAG": "1" },
  "cpu": "2.0",
  "memory": "4Gi",
  "replicaTimeout": 1800,
  "replicaRetryLimit": 1,
  "pollingInterval": 30,
  "minExecutions": 0,
  "maxExecutions": 30,
  "perEnv": {
    "prod":    { "cpu": "1.5", "memory": "3Gi", "maxExecutions": 500 },
    "staging": { "env": { "DEBUG_FLAG": "1" } }
  }
}
```

The deploy script reads the API Container App's env + secrets, overlays the manifest `env`, adds computed keys (`WORKER_MODE`, job name, resource group), and applies one Bicep deployment for all jobs in parallel.

## Appendix C: Public tools referenced

- [Claude Code](https://docs.anthropic.com/en/docs/claude-code) — CLAUDE.md, skills, hooks, MCP, permission modes
- [Azure Container Apps Jobs](https://learn.microsoft.com/azure/container-apps/jobs) + [KEDA Azure Storage Queue scaler](https://keda.sh/docs/scalers/azure-storage-queue/)
- [Bicep](https://learn.microsoft.com/azure/azure-resource-manager/bicep/)
- [ACR Tasks](https://learn.microsoft.com/azure/container-registry/container-registry-tasks-overview)
- [Azure Monitor Log Analytics / KQL](https://learn.microsoft.com/azure/azure-monitor/logs/log-query-overview)
- [Azure CLI configuration / `AZURE_CONFIG_DIR`](https://learn.microsoft.com/cli/azure/azure-cli-configuration)
- [azure/login GitHub Action](https://github.com/Azure/login)
- [GitHub Actions self-hosted runners](https://docs.github.com/actions/hosting-your-own-runners)
- [PostHog Error Tracking](https://posthog.com/docs/error-tracking)
- [pgvector/pgvector Docker image](https://hub.docker.com/r/pgvector/pgvector) — for the migration gate
