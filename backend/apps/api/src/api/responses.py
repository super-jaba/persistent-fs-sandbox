from typing import Any

from pydantic import BaseModel, Field

UNAUTHORIZED_HEADERS = {
    "WWW-Authenticate": {
        "description": "Authentication scheme to retry the request with.",
        "schema": {"type": "string", "example": "Bearer"},
    }
}


class ErrorResponse(BaseModel):
    """Error returned when a request can't be fulfilled."""

    detail: str = Field(
        description="Human-readable explanation of what went wrong.",
        examples=["Invalid or expired token."],
    )


class ValidationIssue(BaseModel):
    """One problem found in the request."""

    loc: list[str | int] = Field(
        description="Where the problem is: the request part (`body`, `query`, "
        "`path`, `header`) followed by the field name.",
        examples=[["body", "username"]],
    )
    msg: str = Field(
        description="Human-readable explanation of the problem.",
        examples=["Field required"],
    )
    type: str = Field(
        description="Machine-readable problem type.", examples=["missing"]
    )
    input: Any = Field(default=None, description="The offending value, if any.")
    ctx: dict[str, Any] | None = Field(
        default=None, description="Extra context about the problem, if any."
    )


class ValidationErrorResponse(BaseModel):
    """Error returned when the request is missing fields or has malformed values."""

    detail: list[ValidationIssue] = Field(
        description="Every problem found in the request."
    )


def error_response(
    description: str,
    *,
    examples: dict[str, Any] | None = None,
    model: Any = ErrorResponse,
    headers: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an entry for a route's ``responses`` that documents an error status.

    Args:
        description: When the status is returned, written for API consumers.
        examples: Example ``detail`` values, keyed by a short name that the docs
            show in a picker. Each is shown as a ``{"detail": ...}`` body.
        model: Schema of the response body. Pass a union to document several
            body shapes under one status.
        headers: OpenAPI header objects sent with the response, keyed by name.

    Returns:
        The OpenAPI response entry, to be put under the status code.

    Example::

        @router.post(
            "/things",
            responses={
                status.HTTP_409_CONFLICT: error_response(
                    "A thing with this name already exists.",
                    examples={"Name taken": "Thing 'foo' already exists."},
                ),
            },
        )
        async def create_thing(...) -> ThingResponse: ...
    """
    response: dict[str, Any] = {"model": model, "description": description}
    if examples:
        response["content"] = {
            "application/json": {
                "examples": {
                    name: {"value": {"detail": detail}}
                    for name, detail in examples.items()
                }
            }
        }
    if headers:
        response["headers"] = headers
    return response


# Example ``detail`` of a ``ValidationErrorResponse``, for ``error_response``.
MISSING_FIELD_DETAIL = [
    {
        "type": "missing",
        "loc": ["body", "username"],
        "msg": "Field required",
    }
]

# The 401 of every route that takes ``CurrentUser``, for ``responses=``.
UNAUTHORIZED_RESPONSE = error_response(
    "The access token is missing, invalid or expired, or its account no longer "
    "exists. Sign in again to get a new token.",
    examples={
        "Missing token": "Not authenticated",
        "Invalid or expired token": "Invalid or expired token.",
    },
    headers=UNAUTHORIZED_HEADERS,
)
