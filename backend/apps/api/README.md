# api

FastAPI server for the backend. Settings are read from `apps/api/.env`
(see `.env.example`), all prefixed with `API_`; env vars override the file.

From the repo root:

- `make api-env` creates `.env` from the example.
- `make api-run` starts the server with the settings in `.env`.
- `make api-dev` starts it in debug mode, with auto-reload and the OpenAPI docs
  (`/docs`, `/redoc`, `/openapi.json`), which are served only when `API_DEBUG=true`.

Routes live in `src/api/routers/`, one router per resource.
