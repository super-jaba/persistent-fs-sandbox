import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from core.infra.storage import SignedUrl
from core.workspaces import (
    InvalidWorkspacePathError,
    WorkspaceFileNotFoundError,
    WorkspaceNotFoundError,
    create_download_url,
    create_upload_url,
    list_files,
    list_workspaces,
)

from api.auth.dependencies import CurrentUser
from api.dependencies import AzureDep, SessionDep
from api.responses import (
    UNAUTHORIZED_HEADERS,
    UNAUTHORIZED_RESPONSE,
    ErrorResponse,
    ValidationErrorResponse,
    error_response,
)

router = APIRouter(prefix="/workspaces", tags=["workspaces"])

_UNAUTHORIZED = error_response(
    "The access token is missing, invalid or expired, or its account no longer "
    "exists. Sign in again to get a new token.",
    examples={
        "Missing token": "Not authenticated",
        "Invalid or expired token": "Invalid or expired token.",
    },
    headers=UNAUTHORIZED_HEADERS,
)
_WORKSPACE_NOT_FOUND_EXAMPLE = (
    "Workspace 0f8fad5b-d9cb-469f-a165-70867728950e not found."
)
_INVALID_PATH_EXAMPLES = {
    "Escaping path": "Path must not contain '.' or '..' segments.",
    "Malformed id": [
        {
            "type": "uuid_parsing",
            "loc": ["path", "workspace_id"],
            "msg": "Input should be a valid UUID",
        }
    ],
}
_PATH_DESCRIPTION = (
    "Relative to the workspace root, with `/` between folders. At most 1,024 "
    "characters; `.` and `..` segments, `\\` and control characters are not "
    "allowed."
)


class WorkspaceResponse(BaseModel):
    """A workspace: the files of one conversation."""

    id: uuid.UUID = Field(
        description="Unique identifier of the workspace.",
        examples=["0196f7a1-0b2a-7c1d-9e3f-5a7b9c1d3e5f"],
    )
    conversation_id: uuid.UUID = Field(
        description="The workspace's conversation. Each workspace has exactly one.",
        examples=["0196f7a1-0b2c-7d4e-8f6a-1b3c5d7e9f02"],
    )
    created_at: datetime = Field(
        description="When the workspace was created, as an ISO 8601 timestamp with "
        "a UTC offset.",
        examples=["2026-11-10T17:08:00Z"],
    )


class FileEntryResponse(BaseModel):
    """One file or folder in a workspace folder."""

    path: str = Field(
        description="Name relative to the listed folder. Folders have no trailing `/`.",
        examples=["q3.xlsx"],
    )
    kind: Literal["file", "folder"] = Field(
        description="`file` or `folder`.", examples=["file"]
    )
    size: int | None = Field(
        description="Size in bytes; null for folders.", examples=[48213]
    )
    modified_at: datetime | None = Field(
        description="When the file was last changed, as an ISO 8601 timestamp with "
        "a UTC offset; null for folders.",
        examples=["2026-11-10T17:08:00Z"],
    )


class FilePathRequest(BaseModel):
    """The file to get a link for."""

    path: str = Field(description=_PATH_DESCRIPTION, examples=["inbox/test.pdf"])


class SignedUrlResponse(BaseModel):
    """A time-limited link to upload or download one file directly."""

    url: str = Field(
        description="Link to send the request to. Anyone holding it can use it "
        "until it expires.",
        examples=["https://files.example.com/ws-0f8f/inbox/test.pdf?sig=..."],
    )
    method: Literal["GET", "PUT"] = Field(
        description="HTTP method to use: `PUT` with the file as the body to "
        "upload, `GET` to download.",
        examples=["PUT"],
    )
    headers: dict[str, str] = Field(
        description="Headers that must be sent with the request; an upload "
        "without them is rejected.",
        examples=[{"x-ms-blob-type": "BlockBlob"}],
    )
    expires_at: datetime = Field(
        description="When the link stops working, as an ISO 8601 timestamp with a "
        "UTC offset.",
        examples=["2026-11-10T17:23:00Z"],
    )


def _http(exc: Exception) -> HTTPException:
    match exc:
        case WorkspaceNotFoundError() | WorkspaceFileNotFoundError():
            return HTTPException(status.HTTP_404_NOT_FOUND, str(exc))
        case InvalidWorkspacePathError():
            return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))
    raise TypeError(f"No status for {type(exc).__name__}") from exc


def _signed_url_response(link: SignedUrl) -> SignedUrlResponse:
    return SignedUrlResponse(
        url=link.url,
        method=link.method,
        headers=link.headers,
        expires_at=link.expires_at,
    )


@router.get(
    "",
    summary="List workspaces",
    response_description="The current user's workspaces, newest first.",
    responses={status.HTTP_401_UNAUTHORIZED: UNAUTHORIZED_RESPONSE},
)
async def list_workspaces_route(
    user: CurrentUser, session: SessionDep
) -> list[WorkspaceResponse]:
    """List the current user's workspaces, each with its conversation.

    Workspaces are created with **Create a conversation**. Deleted ones are not
    listed.

    Requires an access token, sent as `Authorization: Bearer <access_token>`.
    """
    summaries = await list_workspaces(session, user_id=user.id)
    return [
        WorkspaceResponse(
            id=summary.id,
            conversation_id=summary.conversation_id,
            created_at=summary.created_at,
        )
        for summary in summaries
    ]


@router.get(
    "/{workspace_id}/files",
    summary="List files",
    response_description="The folders and files directly inside the folder.",
    responses={
        status.HTTP_401_UNAUTHORIZED: _UNAUTHORIZED,
        status.HTTP_404_NOT_FOUND: error_response(
            "The workspace doesn't exist or belongs to another user.",
            examples={"Workspace not found": _WORKSPACE_NOT_FOUND_EXAMPLE},
        ),
        status.HTTP_422_UNPROCESSABLE_CONTENT: error_response(
            "The folder path is not allowed (`detail` is a message), or the "
            "workspace id is malformed (`detail` is a list of problems).",
            model=ErrorResponse | ValidationErrorResponse,
            examples=_INVALID_PATH_EXAMPLES,
        ),
    },
)
async def list_files_route(
    workspace_id: uuid.UUID,
    user: CurrentUser,
    session: SessionDep,
    azure: AzureDep,
    path: str = "",
) -> list[FileEntryResponse]:
    """List one folder of a workspace the current user owns.

    - **path**: folder to list. Empty or `/` for the root; a leading `/` is
      ignored. Same rules as file paths otherwise.

    Folders come first, then files, each sorted by name. A folder that is empty
    or doesn't exist gives an empty list.

    Requires an access token, sent as `Authorization: Bearer <access_token>`.
    """
    try:
        entries = await list_files(
            session,
            azure.blobs,
            workspace_id=workspace_id,
            user_id=user.id,
            path=path,
        )
    except (WorkspaceNotFoundError, InvalidWorkspacePathError) as exc:
        raise _http(exc) from exc
    return [
        FileEntryResponse(
            path=entry.path,
            kind=entry.kind,
            size=entry.size,
            modified_at=entry.modified_at,
        )
        for entry in entries
    ]


@router.post(
    "/{workspace_id}/files/upload-url",
    summary="Get an upload link",
    response_description="A link to upload the file to, valid for up to 15 minutes.",
    responses={
        status.HTTP_401_UNAUTHORIZED: _UNAUTHORIZED,
        status.HTTP_404_NOT_FOUND: error_response(
            "The workspace doesn't exist or belongs to another user.",
            examples={"Workspace not found": _WORKSPACE_NOT_FOUND_EXAMPLE},
        ),
        status.HTTP_422_UNPROCESSABLE_CONTENT: error_response(
            "The file path is empty, starts with `/` or is otherwise not allowed "
            "(`detail` is a message), or the workspace id or body is malformed "
            "(`detail` is a list of problems).",
            model=ErrorResponse | ValidationErrorResponse,
            examples=_INVALID_PATH_EXAMPLES,
        ),
    },
)
async def upload_url_route(
    workspace_id: uuid.UUID,
    body: FilePathRequest,
    user: CurrentUser,
    session: SessionDep,
    azure: AzureDep,
) -> SignedUrlResponse:
    """Get a link to upload one file into a workspace the current user owns.

    Upload by sending `PUT` to `url` with the file as the body and every header
    in `headers`. Folders in the path don't need to exist. An existing file at the
    path is replaced.

    Requires an access token, sent as `Authorization: Bearer <access_token>`.
    """
    try:
        link = await create_upload_url(
            session,
            azure.blobs,
            workspace_id=workspace_id,
            user_id=user.id,
            path=body.path,
        )
    except (WorkspaceNotFoundError, InvalidWorkspacePathError) as exc:
        raise _http(exc) from exc
    return _signed_url_response(link)


@router.post(
    "/{workspace_id}/files/download-url",
    summary="Get a download link",
    response_description="A link to download the file from, valid for up to 5 minutes.",
    responses={
        status.HTTP_401_UNAUTHORIZED: _UNAUTHORIZED,
        status.HTTP_404_NOT_FOUND: error_response(
            "The workspace doesn't exist or belongs to another user, or it has no "
            "file at the path.",
            examples={
                "Workspace not found": _WORKSPACE_NOT_FOUND_EXAMPLE,
                "File not found": "File 'inbox/test.pdf' not found.",
            },
        ),
        status.HTTP_422_UNPROCESSABLE_CONTENT: error_response(
            "The file path is empty, starts with `/` or is otherwise not allowed "
            "(`detail` is a message), or the workspace id or body is malformed "
            "(`detail` is a list of problems).",
            model=ErrorResponse | ValidationErrorResponse,
            examples=_INVALID_PATH_EXAMPLES,
        ),
    },
)
async def download_url_route(
    workspace_id: uuid.UUID,
    body: FilePathRequest,
    user: CurrentUser,
    session: SessionDep,
    azure: AzureDep,
) -> SignedUrlResponse:
    """Get a link to download one file from a workspace the current user owns.

    Download by sending `GET` to `url`.

    Requires an access token, sent as `Authorization: Bearer <access_token>`.
    """
    try:
        link = await create_download_url(
            session,
            azure.blobs,
            workspace_id=workspace_id,
            user_id=user.id,
            path=body.path,
        )
    except (
        WorkspaceNotFoundError,
        WorkspaceFileNotFoundError,
        InvalidWorkspacePathError,
    ) as exc:
        raise _http(exc) from exc
    return _signed_url_response(link)
