---
name: api-endpoint-docs
description: Rules for documenting every API endpoint in the OpenAPI docs (/docs, /redoc) — each endpoint states its purpose, every success response model with described fields, and every error status code it can return with its body, written for API consumers with no implementation details. Use whenever adding, changing, or reviewing an endpoint, router, request/response model, auth dependency, or any error an endpoint can return (including errors raised in core actions it calls).
---

# Documenting API endpoints

The OpenAPI docs (`/docs`, `/redoc`, `/openapi.json`, served when `API_DEBUG=true`) are the API's contract with its clients. Every endpoint is fully documented there, in the same change that adds or alters it. Routes live in `src/api/routers/`; shared error schemas and helpers live in `src/api/responses.py`.

## What every endpoint must have

1. **`summary=`** on the route decorator: a short title in sentence case ("Sign in", "Get the current user").
2. **Description** — the handler's docstring, which FastAPI renders as Markdown. Cover:
   - what the endpoint is for and what it does, from the client's point of view;
   - whether it needs authentication and how to send it;
   - request rules the client must follow (body encoding, field formats, length limits, case sensitivity);
   - side effects the client can observe (an account is created, a token is issued).
3. **A typed success response**: the handler's return annotation is a Pydantic model (never a bare `dict`), plus `status_code=` when it isn't 200 and `response_description=` saying what the success response means.
4. **`responses=` with every non-2xx status the endpoint can return**, built with `error_response(...)` from `api.responses`:
   - a description of *when* the status is returned, written for clients;
   - `examples=` with one named example per distinct `detail` the client can get;
   - `model=`: `ErrorResponse` (the default) for `{"detail": "<message>"}`, `ValidationErrorResponse` for FastAPI's request validation errors, or a union (`ErrorResponse | ValidationErrorResponse`) when one status can return either shape;
   - `headers=UNAUTHORIZED_HEADERS` on every 401.
5. **Response models documented field by field**: a class docstring (it becomes the schema description) and `Field(description=..., examples=[...])` on every field, stating meaning, units, format and allowed values.

Don't document generic, unplanned 500s; they aren't part of any endpoint's contract. Do document 5xx codes an endpoint returns on purpose (e.g. 503 when a dependency is unavailable).

## Finding every error an endpoint can return

Trace the whole call path, not just the handler body:

- **The handler**: every `HTTPException` it raises and every exception it maps to a status.
- **Its dependencies**, recursively: `CurrentUser` → 401 (`"Not authenticated"` when the header is missing, `"Invalid or expired token."` otherwise); `OAuth2PasswordBearer` and other security schemes; anything else that raises.
- **Core actions it calls**: check their `Raises:` docstrings and how the router maps each exception.
- **Request validation**: any endpoint with path, query, header, cookie or body parameters can return 422 `ValidationErrorResponse`. Document it explicitly (with `MISSING_FIELD_DETAIL` or a fitting example) so it gets a real description. If the same 422 can also carry a policy message, use the union model.

A new error in a core action, dependency or handler means a docs change in the same commit, and so does a removed or renamed error, field or status.

## Never document implementation details

The docs describe *behavior*, not *how* it's built. Never mention in any public text (route descriptions, `summary`, `response_description`, model and field descriptions, examples, tag descriptions):

- libraries, frameworks, algorithms or formats behind the scenes (JWT, HS256, Argon2/bcrypt, SQLAlchemy, Postgres);
- tables, columns, internal modules, functions, classes or exception names;
- settings and env var names (`API_JWT_TTL_MINUTES`), deployment or infrastructure details;
- security mechanisms clients needn't know about (timing-attack protection, dummy hashes, how tokens are verified).

Route handler docstrings and response model docstrings are public text. Put notes for developers in `#` comments instead. Describe what the client sees: "an access token, valid for `expires_in` seconds", not "a signed JWT with an `exp` claim".

## Writing style

- Write for a client developer who can't see the code.
- Be exact: give real limits ("3-32 characters"), real `detail` messages as examples, and the real status codes.
- Use the same name for the same concept everywhere ("access token", "account").
- Keep descriptions short and factual. One concept per sentence.

## Example

```python
@router.post(
    "/sign-in",
    summary="Sign in",
    response_description="The credentials are valid; a new access token.",
    responses={
        status.HTTP_401_UNAUTHORIZED: error_response(
            "The username or password is incorrect.",
            examples={"Wrong credentials": "Incorrect username or password."},
            headers=UNAUTHORIZED_HEADERS,
        ),
        status.HTTP_422_UNPROCESSABLE_CONTENT: error_response(
            "A form field is missing or malformed.",
            model=ValidationErrorResponse,
            examples={"Missing field": MISSING_FIELD_DETAIL},
        ),
    },
)
async def sign_in(form: CredentialsForm, ...) -> TokenResponse:
    """Exchange a username and password for an access token.

    Send `username` and `password` as a form (`application/x-www-form-urlencoded`).
    The username is case-insensitive.
    """
```

## Verify before finishing

1. Dump the schema without a database and check every operation (from `backend/`):

   ```sh
   uv run --package api python - <<'EOF'
   import json
   from api.main import create_app
   from api.settings import Settings

   app = create_app(Settings(debug=True, database_url="postgresql+asyncpg://x@localhost/x", jwt_secret="x"))
   for path, ops in app.openapi()["paths"].items():
       for method, op in ops.items():
           assert op.get("summary") and op.get("description"), (method, path)
           print(method.upper(), path, sorted(op["responses"]))
   EOF
   ```

   Every operation must list exactly the statuses you traced, no more and no fewer.
2. Search the schema for leaked internals, e.g. `jwt`, `hs256`, `hash`, `database`, `sqlalchemy`, `core.`.
3. Run `make api-dev`, open `/docs`, and trigger each documented error with `curl` to confirm the status, body and headers match the docs.
