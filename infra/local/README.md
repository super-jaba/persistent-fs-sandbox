# Local infrastructure

Docker Compose services for local development (`compose.yaml`):

- **postgres**: PostgreSQL 18 on `127.0.0.1:5432`, database/user/password `app`.
  Set `POSTGRES_PORT` to use another host port, and update the `.env` URLs to match.

The credentials are for local use only and match the backend `.env.example` files,
so `make env` followed by `make infra-local-up` is enough to get a working setup.

From the repo root:

- `make infra-local-up` starts the services and waits until they're healthy.
- `make infra-local-down` stops them and keeps the data.
- `make infra-local-logs` follows the logs.
- `make infra-local-reset` stops them and **deletes** the data volume.
