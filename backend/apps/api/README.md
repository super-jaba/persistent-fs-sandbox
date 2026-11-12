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

## Deploying

`Dockerfile` (build context `backend/`) builds the image Azure runs, for both the
API and the migration job (`alembic upgrade head`). In Azure the API signs in to
Postgres with Entra tokens (`API_DATABASE_ENTRA_AUTH=true`) and reads
`API_JWT_SECRET` from Key Vault. Build, migrate and deploy with the `make api-*`
targets; see "Deploying the API" in `infra/azure/README.md`.
