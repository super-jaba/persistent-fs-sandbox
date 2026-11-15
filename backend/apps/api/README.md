# api

FastAPI server for the backend. Settings are read from `apps/api/.env`
(see `.env.example`), all prefixed with `API_`; env vars override the file.

Quick start from the repo root, with Docker running:

```sh
make env              # apps/api/.env and packages/core/.env from their examples
make infra-local-up   # local Postgres (infra/local)
make migration-up     # apply migrations
make api-dev
```

Targets:

- `make api-env` creates `.env` from the example (`make env` also creates core's).
- `make api-run` starts the server with the settings in `.env`.
- `make api-dev` starts it in debug mode, with auto-reload and the OpenAPI docs
  (`/docs`, `/redoc`, `/openapi.json`), which are served only when `API_DEBUG=true`.

Routes live in `src/api/routers/`, one router per resource.

`API_LOG_LEVEL` sets the log level (default `INFO`; `NONE` leaves logging
unconfigured). Core actions log writes at INFO and reads at DEBUG.

## Auth

- `POST /auth/sign-up` and `POST /auth/sign-in` take form-encoded `username` and
  `password` (OAuth2 password flow, so the docs' Authorize button works) and return
  `{"access_token", "token_type": "bearer", "expires_in"}`.
- Protected routes take `Authorization: Bearer <token>` and depend on
  `CurrentUser` from `api.auth.dependencies`; `GET /me` returns the current user.
- Tokens are HS256 JWTs signed with `API_JWT_SECRET`, valid for
  `API_JWT_TTL_MINUTES`. User creation and lookup live in `core.users`.

## Chat

- `POST /conversations` creates a conversation with its own workspace (container
  and volume created at once, so files can be uploaded before the first message).
  `GET /workspaces` lists a user's workspaces with their `conversation_id`.
- `POST /conversations/{id}/turns {prompt}` records the message as a `starting`
  turn (`202`; `409` while another turn is active), due at once, and rings the
  launch doorbell (`LPUSH turns:launch` in Redis). A recovery loop claims the turn
  and launches it (`core.conversations.launch_turn`): a new sandbox from
  `API_AZURE__SANDBOX_DISK_IMAGE_ID` with the workspace mounted and the turn
  egress policy, `turn.json` on its local disk, and the runner started detached.
  A failed launch fails the turn (`error`). Redis isn't durable, so the ring only
  wakes a loop sooner; without it the next poll (2 s) finds the turn anyway.
- A turn that fails, is lost or is stopped (`POST /turns/{id}/stop`, reason
  `cancelled`) goes `stopping` first. It is still active, so the conversation stays
  locked, and its runner gets 409 from then on. It becomes `failed` only once its
  sandbox is confirmed gone, so nothing can still be changing the workspace.
- **Recovery loop** (`core.conversations.run_recovery`, started in the lifespan on
  every replica; `API_TURN_RECOVERY=false` turns it off). Every status change sets
  `turns.check_at` in its own transaction; the loop claims due turns with
  `FOR UPDATE SKIP LOCKED` (a claim pushes `check_at` out 120 s, so a crashed
  replica's turns come back) and acts on each one's current status: it launches
  turns waiting for a launch (claimed for 300 s, with slots of their own; a launch
  lost with its replica is retried until the 10 min launch budget runs out, and
  one cancelled at shutdown is due again at once), deletes the
  sandbox of every finished or stopping turn, fails stopping turns once the sandbox
  is gone, stops turns past `turns.deadline_at`, and probes a running turn whose
  heartbeat is older than 60 s. The probe fails it as `lost` if the runner is gone,
  or alive but silent for 5 min; a missing heartbeat alone never fails a turn.
- Launching needs `API_INTERNAL_BASE_URL`, the URL sandboxes reach the API on
  (its public ingress). Turn limits: `API_TURN_TIMEOUT_S` (1800),
  `API_TURN_MAX_TURNS` (100); `API_LAUNCH_CONCURRENCY` (20) caps the launches the
  recovery loop runs at once per process. A process with `API_TURN_RECOVERY=false`
  launches nothing, so some replica must run the loop.
- `POST /conversations/{id}/prewarm` (the UI calls it while the user types) queues
  a `sandbox_prewarms` row. The recovery loop drives it in the launch slots left
  over: it starts creating the sandbox, labelled with a turn id the row reserves.
  `start_turn` adopts a prewarm that is still `creating`, or `ready` and not past
  `expires_at`, and creates the turn with that id, so the launch finds the sandbox
  and skips the create. `expires_at` is 5 min after the request, or earlier if
  the sandbox's remaining lifetime (`API_SANDBOX_LIFETIME_S`, 3600, the group's
  `defaultTimeoutSeconds`) would no longer fit `API_TURN_TIMEOUT_S` plus a grace.
  A prewarm never touches a sandbox it didn't create: if the conversation has an
  active turn, or the workspace already has a sandbox, it just fails. One nobody
  adopts in time has its own sandbox deleted.
- `GET /turns/{id}/events` streams a turn's live events as SSE (Bearer auth, so
  browsers use a streaming `fetch`). One message per batch: `id:` is the Redis
  stream id, `data:` is `{"events": [...]}` (`agent_protocol` events). The API
  publishes `turn_status: running` when the sandbox is up, `stopping` when it
  stops, and `completed`/`failed` when the turn ends, which closes the stream. It
  also sends `liveness` (no `id:`, not stored) when the runner has been silent for
  45 s, and again when it is heard from. Connections end after ~220 s
  (ingress cuts at 240 s); clients reconnect with `Last-Event-ID`. The route closes
  its database session before streaming. Streams live in Redis (`core.streams`):
  one per turn, expiring an hour after it ends.
- `GET /conversations/{id}` (with `active_turn`), `GET /turns/{id}` and
  `GET /conversations/{id}/messages?after_seq=&limit=` read state and history.

## Internal routes (runner)

`src/api/routers/internal.py` serves the routes in `agent_protocol.routes` to a
turn's runner; they are left out of the OpenAPI docs. Each call needs:

- `X-Sandbox-Auth: <API_SANDBOX_AUTH_SECRET>`. In Azure the sandbox egress proxy
  adds it from the sandbox group secret `sandbox-auth`, which must hold the same
  value; outside a sandbox the caller sends it itself. Missing or wrong → 401.
- `Authorization: Bearer <turn token>`, the token `set_turn_launched` issued for
  the turn. Missing → 401; not the token of that turn or session → 403.

The runner first checks in (`POST /internal/turns/{id}/start`), before the agent
does anything. That moves the turn from `starting` to `running` and opens its live
stream; a turn stopped before then is already `failed`, so the check-in gets 409
and the runner exits without starting the agent. Every other route needs a running
turn. A turn that is no longer running gets 409, and the runner must stop; saves of
entries are the exception, taken while the turn is stopping too, so one under way
when the user stops the turn is kept. Entries of
a session other than the conversation's get 422; the runner reports the turn failed. The events
route checks the token against the hash cached in Redis at launch (the database
only on a cache miss), then appends the batch to the turn's stream; a resent batch
adds nothing twice. The heartbeat route checks the token the same way and stores
the Redis time of the beat (`turn:{id}:hb`); it never writes to Postgres either.

## Deploying

`Dockerfile` (build context `backend/`) builds the image Azure runs, for both the
API and the migration job (`alembic upgrade head`). In Azure the API signs in to
Postgres with Entra tokens (`API_DATABASE_ENTRA_AUTH=true`). Each process keeps its
own pool (`API_DATABASE_POOL_SIZE` 20 plus `API_DATABASE_MAX_OVERFLOW` 10; a request
waits `API_DATABASE_POOL_TIMEOUT_S` 10 s for a connection). Behind PgBouncer in
transaction mode (off for now; see `infra/azure/README.md`), set
`API_DATABASE_PGBOUNCER=true`. It reads
`API_JWT_SECRET` and `API_SANDBOX_AUTH_SECRET` from Key Vault. Build, migrate and deploy with the `make api-*`
targets; see "Deploying the API" in `infra/azure/README.md`.
