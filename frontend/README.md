# Frontend

Vite + React 19 + TypeScript web app for the agent workspace: sign in, the
workspaces grid, and a workspace with its file browser and conversation. Screens:
the "Agent workspace UI" design canvas.

## Run it

```sh
make web-install          # npm ci
make api-dev              # the API on :8000, in another terminal
make web-dev              # http://localhost:3000
```

In dev, requests go to `/api/*` on the Vite server, which proxies them to
`http://localhost:8000` (set `API_PROXY_TARGET` to change it), so the API needs
no CORS setup. Uploads and downloads go straight to Blob storage with signed
links; its CORS rules (`corsOrigins` in `infra/azure/main.bicepparam`) already
allow `http://localhost:3000`. For a build served from another origin, set
`VITE_API_URL` (see `.env.example`) and add the origin to `API_CORS_ORIGINS` and
`corsOrigins`.

## Checks

```sh
make web-lint             # oxlint, tsc -b, prettier --check
make web-format           # prettier --write
make web-test             # vitest
make web-types            # regenerate src/api/schema.d.ts from the API code
```

`make web-types openapi=http://localhost:8000/openapi.json` reads a running API
instead (served when `API_DEBUG=true`).

## Layout

- `src/api/`: one function per endpoint, `client.ts` (bearer token, `ApiError`,
  401 signs out), query keys and shared query options. `schema.d.ts` is generated.
- `src/auth/`: session in memory and sessionStorage (survives a reload, not a new
  tab), sign-out timer at expiry, `RequireAuth`.
- `src/features/workspaces/`: the grid. `WorkspaceCard` already takes the optional
  `title`, `files_summary`, `last_activity_at` and `has_active_turn` fields the API
  doesn't return yet.
- `src/features/workspace/`: `/w/new` and `/w/:conversationId` are one route, so
  the page survives the URL swap after `useEnsureConversation` creates the
  conversation on the first upload.
  - `files/`: lazy folder tree, uploads (XHR for progress, three at a time, asks
    before replacing), downloads (a fresh signed link per click).
  - `chat/`: saved history (`model/fromHistory.ts`) rendered as messages and tool
    cards (`model/toolView.ts`); `model/types.ts` is the item shape the live
    stream will also produce.

## Not here yet

Sending a turn, the live event stream and the turn status bar are being built
separately. `Composer` takes an `onSend` prop for it; without one, Send stays
disabled.
