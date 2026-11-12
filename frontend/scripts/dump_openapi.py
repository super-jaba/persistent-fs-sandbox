"""Print the API's OpenAPI schema without starting the server.

Run from backend/: ``uv run python -I ../frontend/scripts/dump_openapi.py``.
Settings the schema doesn't depend on get placeholders, so no ``.env`` is needed.
"""

import json
import os
import sys

_PLACEHOLDERS = {
    "API_DATABASE_URL": "postgresql+asyncpg://openapi@localhost/openapi",
    "API_JWT_SECRET": "openapi",
    "API_SANDBOX_AUTH_SECRET": "openapi",
    "API_AZURE__SUBSCRIPTION_ID": "openapi",
    "API_AZURE__STORAGE_ACCOUNT": "openapi",
    "API_AZURE__STORAGE_ACCOUNT_ID": "openapi",
    "API_AZURE__SANDBOX_RESOURCE_GROUP": "openapi",
    "API_AZURE__SANDBOX_GROUP": "openapi",
    "API_AZURE__SANDBOX_VOLUME_IDENTITY_ID": "openapi",
}


def main() -> None:
    for name, value in _PLACEHOLDERS.items():
        os.environ.setdefault(name, value)
    # The schema is only served in debug mode.
    os.environ["API_DEBUG"] = "true"
    os.environ["API_LOG_LEVEL"] = "NONE"

    from api.main import create_app

    json.dump(create_app().openapi(), sys.stdout, indent=2)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
