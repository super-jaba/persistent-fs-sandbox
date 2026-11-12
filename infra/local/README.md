# Local infrastructure

Docker Compose services for local development (`compose.yaml`):

- **postgres**: PostgreSQL 18 on `127.0.0.1:5432`, database/user/password `app`.
  Set `POSTGRES_PORT` to use another host port, and update the `.env` URLs to match.
- **redis**: Redis 8 on `127.0.0.1:6379`, no password and no volume (it only holds
  live turn events). Set `REDIS_PORT` to use another host port. To use the Azure
  cluster instead, take `API_REDIS_URL` from `make infra-outputs`.

The credentials are for local use only and match the backend `.env.example` files,
so `make env` followed by `make infra-local-up` is enough to get a working setup.

From the repo root:

- `make infra-local-up` starts the services and waits until they're healthy.
- `make infra-local-down` stops them and keeps the data.
- `make infra-local-logs` follows the logs.
- `make infra-local-reset` stops them and **deletes** the Postgres data volume.
