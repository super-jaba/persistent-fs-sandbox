# Agents with a persistent filesystem

A chat platform on Azure where each conversation has its own Claude Code agent
(`claude-haiku-5-5`) and its own persistent workspace. The agent runs Bash and
Python against the workspace files, and its activity streams live to the browser.
A conversation can sit idle for any length of time and pick up where it left off,
with the same files and context.

The central design choice: **compute is disposable and exists only while a turn
runs.** Every user message gets a fresh, isolated machine (an ACA sandbox,
4 vCPU / 8 GiB). The workspace is mounted into it, the agent's session is resumed
from the database, and the machine is deleted once the turn is saved. All state
lives in durable stores (Blob, Postgres), so nothing is lost when compute stops,
and an idle conversation costs no compute.

## Contents

- [Architecture](#architecture)
- [How a turn runs](#how-a-turn-runs)
- [Persistence and resume](#persistence-and-resume)
- [Live streaming](#live-streaming)
- [Files and formats](#files-and-formats)
- [No secrets in chat](#no-secrets-in-chat)
- [Capacity and scaling](#capacity-and-scaling)
- [Reliability](#reliability)
- [Load testing](#load-testing)
- [Limits](#limits)
- [Repository layout](#repository-layout)
- [Running it](#running-it)

## Architecture

```mermaid
flowchart LR
    B[Browser<br/>React SPA] -- REST + SSE --> API
    B -- signed links<br/>upload / download --> BLOB

    subgraph app [Container Apps, centralus]
        API[API replicas 1–3<br/>FastAPI + recovery loop]
    end

    API -- turns, transcripts --> PG[(Postgres<br/>Flexible Server)]
    API -- live events, heartbeats,<br/>launch doorbell --> R[(Azure Managed<br/>Redis)]
    API -- create / delete<br/>sandboxes --> SG

    subgraph SG [ACA sandbox group, eastus2]
        S1[Sandbox: turn A<br/>runner + Claude Code]
        S2[Sandbox: turn B]
        S3[Sandbox: …]
    end

    S1 -- /workspace mount --> BLOB[(Blob Storage<br/>1 container per workspace)]
    S1 -- egress proxy:<br/>deny by default --> EXT[api.anthropic.com<br/>API /internal routes]
```

| Component | Role | Code |
|---|---|---|
| **Web app** | Sign-in, workspaces grid, chat with live activity, file browser with upload and download | `frontend/` |
| **API** | Auth, conversations, turns, SSE, signed file links, internal routes for runners. Every replica also runs the **recovery loop**, which launches, watches and cleans up turns | `backend/apps/api/`, `backend/packages/core/` |
| **Runner** | Baked into the sandbox image. Runs one turn with the Claude Agent SDK, streams events, ships the transcript at save points, reports the result | `backend/apps/sandbox/` |
| **Protocol** | Pydantic models for the API ↔ runner contract, shared so the two sides can't drift | `backend/packages/agent-protocol/` |
| **Infra** | Bicep for everything: identities, registry, Key Vault, storage, Redis, Postgres, sandbox group, Container Apps | `infra/azure/` |

The **API** never runs agents. It is stateless: any replica can serve any request
or SSE stream (events live in Redis), and any replica can launch any turn (the
queue lives in Postgres). The **runner** never imports `core` and holds no secrets.
It only talks to the API's `/internal` routes, with a bearer token scoped to its
turn.

## How a turn runs

1. **Send.** `POST /conversations/{id}/turns` writes a `starting` turn and rings a
   Redis "doorbell". It returns `202` at once, or `409` if the conversation already
   has an active turn.
2. **Claim.** A recovery loop on some replica claims the turn from Postgres
   (`FOR UPDATE SKIP LOCKED` on a `check_at` column). The doorbell only wakes the
   loop sooner. Without it, the next 2 s poll finds the turn anyway.
3. **Launch.** The loop creates a sandbox from the runner's disk image, with the
   workspace's blob container mounted at `/workspace` and a deny-by-default egress
   policy. It writes `turn.json` to the sandbox's local disk and starts the runner.
   If the UI already **prewarmed** a sandbox while the user was typing, the launch
   adopts it and skips the create.
4. **Check in.** The runner calls `/internal/turns/{id}/start` before the agent
   does anything. Only this makes the turn `running`. A turn stopped in the
   meantime gets `409`, and the agent never starts.
5. **Work.** The runner resumes the Claude session (on later turns) and runs the
   agent. Events stream to the API every 150 ms, heartbeats go every 15 s, and the
   transcript is saved before every mutating tool call.
6. **Finish.** The runner reports the result. The API publishes
   `completed`/`failed` (which ends the SSE stream), and the recovery loop deletes
   the sandbox.

Typical timings on the deployed system: sandbox running **3–4 s** after send,
first token or tool call at **~6 s**.

## Persistence and resume

| State | Where | Survives |
|---|---|---|
| Workspace files (uploads, scripts, outputs) | One Blob container per workspace, mounted into each turn's sandbox as an `AzureBlobByo` volume. Soft delete and versioning are on | Idle time, sandbox deletion, API restarts, redeploys |
| Conversation context | The Claude Code transcript, saved entry by entry into Postgres (`session_entries`). Entries too large for a row go to a transcripts blob container | The same |
| Turn lifecycle | `turns` rows with a status column and `check_at` | The same |
| Live events | Redis streams, one per turn, expiring an hour after the turn ends | Only as long as needed to replay a turn to a reconnecting client |

**How compute starts, stops and reconnects to state:**

- **Start:** a new sandbox per turn, booted from a prebuilt disk image, with the
  workspace mounted.
- **Stop:** the sandbox is deleted as soon as its turn is saved. The sandbox
  group's 1 h lifetime is a last-resort cutoff.
- **Reconnect:** the next turn's sandbox mounts the same container and resumes the
  session through a load-only SDK `SessionStore` that reads the saved entries.
  The agent sees the same files and the same conversation, as if it had never
  left.

The system prompt tells the agent that only `/workspace` persists, to keep its
scripts in `/workspace/scripts/`, and to edit existing outputs rather than recreate
them. That is what makes the workflow's "add a column to that workbook" step
modify the existing file.

**Save points.** The CLI writes its transcript asynchronously, so the runner hooks
`PreToolUse` on `Bash|Write|Edit|NotebookEdit`. It waits until the tool call is in
the transcript, then ships everything up to it and waits for the ack. Every
decision is durable *before* it changes the workspace. If a save fails, the tool
is denied and the turn ends cleanly instead of running ahead of its saved history.

## Live streaming

- The runner runs the SDK with partial messages on and **forces Claude Code's
  fine-grained tool streaming on**. Otherwise a long tool input can arrive in one
  piece, and a large script would not visibly stream while being written.
- Stream events become `text_delta`, `tool_start`, `tool_input_delta` and
  `tool_result` events. They are batched every 150 ms and posted to the API, which
  appends them to the turn's Redis stream (resent batches are deduplicated by
  sequence number).
- `GET /turns/{id}/events` serves the stream as SSE. Each message's `id:` is the
  Redis stream id, so a client that reconnects with `Last-Event-ID` resumes exactly
  where it was. ACA ingress cuts requests at 240 s, so the API ends each
  connection after ~220 s and the client reconnects transparently.
- In the UI, text grows with a caret, and a tool's JSON input is parsed
  incrementally (`partial-json`) into its card. A reload mid-turn replays the turn
  from the start without showing anything twice.
- If the runner goes quiet for 45 s, the API sends a `liveness` event and the UI
  shows "Taking longer than usual…". The UI shows no internals.

## Files and formats

- **Upload and download go straight to Blob** with short-lived signed links from a
  user-delegation key, so no account key exists anywhere and file bytes never pass
  through the API. The file browser shows a lazy folder tree, uploads with
  progress, and marks files changed by the current or last turn. It refreshes
  while the agent works.
- **The sandbox image includes** pandas, openpyxl, python-docx, pdfplumber, pymupdf
  and poppler-utils.
- **Images and PDFs reach the model as image or document input** through the SDK's
  `Read` tool. For large PDFs, the agent first checks the page count and text
  layer, then `Read`s only the page range it needs.

Every required format was exercised in every session of the
[load tests](#load-testing). The agent read JPEG, PNG, a scanned PDF, DOCX, CSV and
TXT, with the key text in the images and the scanned PDF existing only as pixels.
It created XLSX, DOCX, PNG, JPEG, PDF, CSV and TXT, and later edited the DOCX and
XLSX in place on a new machine. All of it passed in 50/50 and 150/150 sessions,
with no OCR tool used.

**Unsupported or limited:** see [Limits](#limits).

## No secrets in chat

**The sandbox contains no secrets to leak:**

- The Anthropic key and the API's shared secret are sandbox group secrets. The
  sandbox's **egress proxy injects them into requests on the way out** (`x-api-key`
  for `POST api.anthropic.com/v1/messages*`, `X-Sandbox-Auth` for the API's
  `/internal/*`). Inside the sandbox, `ANTHROPIC_API_KEY` is the string
  `placeholder`.
- **Egress is deny-by-default.** Only those two destinations are reachable. There
  is no internet, pip or apt, and `WebFetch`/`WebSearch` are disabled (WebSearch
  would run on Anthropic's side and bypass the proxy).
- The only credential in the sandbox is the runner's bearer token. It is scoped to
  one turn, stored hashed, and useless once the turn ends.

**The platform keeps secrets out of the sandbox too:**

- Key Vault is the single source of truth for secrets.
- Postgres and Redis use Entra ID only, with no passwords. Storage has shared-key
  access off.
- Each component runs as its own managed identity, with least-privilege roles.

## Capacity and scaling

**The per-session budget is enforced by construction.** Each active session
(running turn) gets its own sandbox of 4 vCPU / 8 GiB, which is the 6 GB budget
plus headroom and never above 8 GB. A session that tries to use more fails inside
its own sandbox and affects no one else. Idle sessions use no compute. The API runs
at 1 vCPU / 2 GiB per replica.

| Resource | Today | Headroom at 50 concurrent turns |
|---|---|---|
| Sandbox cores (eastus2 quota) | 300 cores = **75 concurrent XL turns** | 200 cores used |
| API replicas | 1–3, launch concurrency 20 per process | 1 replica handled 150 concurrent sessions |
| Postgres (D2ds_v5) | 859 max connections, 30 per replica | CPU < 5 %, 20 active connections |
| Sandboxes control-plane API | 3,000 req/min per region | Paced by a token-bucket throttle with 429 retries |

**To thousands of parallel agents, without redesign:**

- **Sandboxes:** raise the core quota, then shard across sandbox groups and
  regions. A turn only needs its workspace container and the API URL, so routing a
  turn to a group is a per-launch choice.
- **API:** add replicas. They share nothing but Postgres and Redis, and the
  `SKIP LOCKED` queue already spreads launches across them.
- **Postgres:** the first resource that grows with the session count is **disk
  IOPS**: 24 % at 50 sessions, 76 % at 150. Provision IOPS, or a larger SKU,
  before going past ~150. Connection pooling through built-in PgBouncer
  (transaction mode) is wired up behind one flag. Large transcript entries already
  bypass Postgres.
- **Redis:** a larger Azure Managed Redis tier. It holds only short-lived streams
  and heartbeats, which shard by turn id.
- **Blob:** one container per workspace scales on its own.

## Reliability

The backend recovers on its own. The UI never shows a "check" button or internals.

- **One recovery loop, one queue.** Every status change sets `turns.check_at`. The
  loop claims due turns and acts on each one's current status: it launches,
  probes, stops overdue turns and deletes sandboxes. A claim pushes `check_at` out
  by 120 s, so a crashed replica's turns come back on their own.
- **Launches are idempotent.** A launch cut off midway (for example, by a replica
  restart) is retried. It adopts the sandbox it already labelled for that turn,
  never starts a second runner, and never lets two sandboxes mount one workspace.
- **Stopping is a state, not a guess.** A stopped, failed or lost turn goes to
  `stopping` and keeps the conversation locked. It becomes `failed` only once its
  sandbox is confirmed gone, so nothing can still be writing to the workspace when
  the next turn starts.
- **Lost runners are detected.** Heartbeats live in Redis, not Postgres. A turn
  silent for 60 s gets probed, and it is failed as `lost` only if the runner is
  gone, or alive but silent for 5 min.
- **No foreign deletes.** Prewarm never touches a sandbox it didn't create. If the
  workspace is busy, the prewarm simply fails.

## Load testing

The deployed system was load-tested end to end. Each simulated user had its own
account, conversation, workspace, sandbox and live SSE stream, and drove the API
exactly as the browser does (REST plus SSE with `Last-Event-ID`).

**Each session ran two turns:**

1. **Work turn.** The agent started a process that allocated the session's memory
   target and touched every page, so the memory was really resident. It held that
   memory until a barrier time shared by all sessions, so every session was loaded
   **at the same moment**. Meanwhile the agent:
   - read six uploads: JPEG, PNG, scanned PDF, DOCX, CSV and TXT. Each hid a code
     word unique to the session, and in the images and the scanned PDF the word
     existed only as pixels;
   - created seven outputs: XLSX, DOCX, PNG chart, JPEG thumbnail, merged PDF, CSV
     and TXT.
2. **Edit turn.** On a **new** sandbox, the agent edited the DOCX and XLSX in
   place, showing that the workspace outlives the compute.

**Three configurations were run:**

| Run | Sessions | Sandbox (as seen inside) | Memory held at the same time | Turns completed | HTTP errors |
|---|---|---|---|---|---|
| Full budget | 50 | 4 CPU / 8.38 GB | **50 × 6 GB = 300 GB** for 215 s | 100/100 | 0 |
| Runaway sessions | 50 + 2 asking for 9 GB | 4 CPU / 8.38 GB | 50 × 6 GB for 241 s | 100/100 | 0 |
| Scale-out | 150 | 1 CPU / 1.24 GB | 150 × 0.25 GB for 313 s | 300/300 | 0 |

**Full budget: 50 users at 6 GB each, all at once.**

- 300 GB was resident across 50 distinct machines (50 distinct boot ids).
- Peak RSS was at least 95 % of 6 GB in every session, and each sandbox still had
  at least 1.85 GB free while holding 6 GB and working.
- Every format was read, created and edited in 50/50 sessions. The images and
  scanned PDF were opened with the `Read` tool, with no OCR. No session ever saw
  another session's files.

**Runaway sessions die alone.** Two extra sessions tried to allocate 9 GB in their
8 GiB sandboxes and got `MemoryError` right away. Their turns still completed, with
the agent reporting the error, and the other 50 sessions passed every check.

**Scale-out: 150 sessions at once.** Sandboxes were shrunk to 0.5 core / 1 GiB
only so that 150 fit the 300-core quota. Everything around the sandboxes held:
launch, lifecycle, live delivery, durable workspaces and cleanup.

- Each session did the same file work as at full budget, and all of it passed in
  150/150 sessions.
- The agent did all the PDF, DOCX, XLSX and image work within about 1 GB.

**Latency held under load:**

| | 50 sessions, p50 / p95 | 150 sessions, p50 / p95 |
|---|---|---|
| send → sandbox running | 3.7 / 8.0 s | 5.2 / 10.1 s |
| send → first token or tool call | 6.2 / 13.9 s | 8.1 / 14.4 s |
| edit turn on a new sandbox, send → done | 13.9 / 17.0 s | 14.4 / 24.3 s |

**The backing services had headroom:**

| Sessions | Postgres CPU | Postgres memory | Active connections | Failed connections | Disk IOPS used |
|---|---|---|---|---|---|
| 50 | 4.6 % | 19.2 % | 20 | 0 | 24 % |
| 150 | 9.0 % | 23.1 % | 66 | 0 | **76 %** |

- No API 5xx responses, pool timeouts or tracebacks occurred in any run.
- No model rate-limit errors occurred at 150 concurrent Haiku agents.

**Earlier short-turn runs:** chat, reports, tool use and stops at 10, 25, 50, 100
and 150 sessions. Every turn ended as expected, with 0 HTTP errors.

## Limits

**Formats and tools:**

- **No LibreOffice:** DOCX can't be rendered to PDF or images, so the model sees a
  DOCX as text and structure (python-docx), not as a page image.
- **No packages at runtime:** there is no pip, apt or internet in the sandbox.
  Libraries beyond the image's set need a new image.
- **Disabled SDK features:** `WebFetch`, `WebSearch` and subagents (`Task`) are
  disabled, and background Bash is denied, since it would be killed at turn end.
  Thinking is off because live events don't carry it, so the UI would show nothing
  while the model thinks.

**Turn limits:**

- One active turn per conversation.
- A Bash call times out after 10 min, and a turn after 30 min.
- The live stream caps a tool result at 4,000 characters.

**Capacity and deployment:**

- **75 concurrent XL turns** under the current 300-core quota. 150 concurrent
  sessions were tested at 1 GiB per sandbox, not 8 GiB.
- **Tested deployment:** one region and Haiku only, measured from one client
  machine over the internet.
- **Not tested: an API restart under load.** Launches and claims are built to
  survive it, but no run has exercised it yet.

## Repository layout

```
backend/
  apps/api/                 FastAPI app: routers, auth, settings
  apps/sandbox/             the turn runner + sandbox Dockerfile
  packages/core/            business logic: turns, launch, recovery, prewarm, streams, storage
  packages/agent-protocol/  API ↔ runner contract
  alembic/                  migrations
frontend/                   Vite + React 19 + TypeScript
infra/azure/                Bicep (layers: shared, data, compute, app)
infra/local/                Postgres + Redis for local development
notes/                      the assignment
```

Each component has its own README with details.

## Running it

**Locally** (Docker running):

```sh
make env && make infra-local-up && make migration-up
make api-dev        # :8000
make web-install && make web-dev   # :3000
```

**On Azure:** `make infra-deploy`, `make api-image api-migrate api-deploy`,
`make sandbox-image-push sandbox-disk-image`, and `make web-image web-deploy`. The
full first-deploy order and how the pieces connect are in
[`infra/azure/README.md`](infra/azure/README.md).

**Checks:**

- `make lint` and `make test` (backend), and `make web-lint` and `make web-test`
  (frontend).
- CI runs Python lint on the changed uv workspaces, and Bicep lint.

## Beyond the brief

- **Sandbox prewarm.** The UI asks for a sandbox while the user types, so it's
  often already running when the message is sent.
- **Idempotent runner ↔ API calls.** Every call is safe to retry: event `seq`
  deduplicates resent batches, transcript entries are deduplicated by key, and
  `complete` treats a lost-response `409` as success.
- **Co-location.** The API and Redis were moved next to Postgres (centralus) to
  cut database round-trip time per request.
- **Agent-operable repo.** Claude Code skills for migrations, endpoint docs, Bicep
  and code standards live next to the code they govern.
- **Safety rails in infra.** Deploys are incremental only, and every change is
  reviewed with what-if first.
