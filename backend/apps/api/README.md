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
  turn (`202`; `409` while another turn is active), then launches it in the
  background (`api.launcher.TurnLauncher` → `core.conversations.launch_turn`): a new
  sandbox from `API_AZURE__SANDBOX_DISK_IMAGE_ID` with the workspace mounted and the
  turn egress policy, `turn.json` on its local disk, and the runner started
  detached. A failed launch ends the turn as `failed (error)`. When the runner
  reports the result, the sandbox is deleted in the background.
- Launching needs `API_INTERNAL_BASE_URL`, the URL sandboxes reach the API on
  (its public ingress). Turn limits: `API_TURN_TIMEOUT_S` (1800),
  `API_TURN_MAX_TURNS` (100); `API_LAUNCH_CONCURRENCY` (20) caps launches in flight
  per process.
- `GET /conversations/{id}` (with `active_turn`), `GET /turns/{id}` and
  `GET /conversations/{id}/messages?after_seq=&limit=` read state and history.

## Internal routes (runner)

`src/api/routers/internal.py` serves the routes in `agent_protocol.routes` to a
turn's runner; they are left out of the OpenAPI docs. Each call needs:

- `X-Sandbox-Auth: <API_SANDBOX_AUTH_SECRET>`. In Azure the sandbox egress proxy
  adds it from the sandbox group secret `sandbox-auth`, which must hold the same
  value; outside a sandbox the caller sends it itself. Missing or wrong → 401.
- `Authorization: Bearer <turn token>`, the token `set_turn_running` issued for the
  turn. Missing → 401; not the token of that turn or session → 403.

A turn that is no longer running gets 409, and the runner must stop. Entries of
a session other than the conversation's get 422; the runner reports the turn failed. The events
route checks the token but drops the events until streaming exists.

## Deploying

`Dockerfile` (build context `backend/`) builds the image Azure runs, for both the
API and the migration job (`alembic upgrade head`). In Azure the API signs in to
Postgres with Entra tokens (`API_DATABASE_ENTRA_AUTH=true`) and reads
`API_JWT_SECRET` and `API_SANDBOX_AUTH_SECRET` from Key Vault. Build, migrate and deploy with the `make api-*`
targets; see "Deploying the API" in `infra/azure/README.md`.
