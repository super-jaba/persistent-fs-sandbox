# api

FastAPI server for the backend. Settings are read from `backend/.env`
(see `backend/.env.example`), all prefixed with `API_`.

Run it from the repo root with `make api-run`. OpenAPI docs (`/docs`, `/redoc`,
`/openapi.json`) are served only when `API_DEBUG=true`.

Routes live in `src/api/routers/`, one router per resource.
