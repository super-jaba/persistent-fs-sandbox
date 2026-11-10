from dataclasses import dataclass
from datetime import datetime
from typing import Literal


@dataclass(frozen=True)
class BlobEntry:
    """One item in a workspace directory listing.

    Attributes:
        path: Name relative to the listed directory, e.g. ``"q3.xlsx"`` or
            ``"reports"``. Folders have no trailing slash.
        kind: ``"file"`` for a blob, ``"folder"`` for a virtual directory.
        size: Size in bytes; None for folders.
        modified_at: Last modification time; None for folders.
    """

    path: str
    kind: Literal["file", "folder"]
    size: int | None
    modified_at: datetime | None


@dataclass(frozen=True)
class SignedUrl:
    """A time-limited link a client uses to read or write one blob directly.

    Attributes:
        url: Blob URL with a user delegation SAS.
        method: HTTP method the link is valid for.
        headers: Headers the client must send with the request, e.g.
            ``{"x-ms-blob-type": "BlockBlob"}`` for PUT.
        expires_at: When the link stops working (UTC).
    """

    url: str
    method: Literal["GET", "PUT"]
    headers: dict[str, str]
    expires_at: datetime
