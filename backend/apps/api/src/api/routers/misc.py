from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

router = APIRouter(tags=["misc"])


class HealthResponse(BaseModel):
    """Service health status."""

    status: Literal["ok"] = Field(
        default="ok", description="Always `ok` when the service is up."
    )


@router.get(
    "/health",
    summary="Check service health",
    response_description="The service is up.",
)
async def health() -> HealthResponse:
    """Report that the service is up and handling requests.

    Use it for liveness checks. No authentication is required.
    """
    return HealthResponse()
