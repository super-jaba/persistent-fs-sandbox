from .errors import InvalidWorkspacePathError

MAX_PATH_LENGTH = 1024


def normalize_dir_path(path: str) -> str:
    """Return the canonical form of a folder path inside a workspace.

    A leading ``/`` is dropped, so ``"/"`` and ``""`` both mean the root.

    Args:
        path: Folder path as sent by the client, e.g. ``"reports/"``.

    Returns:
        The path without leading, trailing or repeated slashes; ``""`` for the root.

    Raises:
        InvalidWorkspacePathError: If the path is too long, has ``.`` or ``..``
            segments, or contains ``\\`` or control characters.
    """
    return "/".join(_segments(path))


def normalize_file_path(path: str) -> str:
    """Return the canonical form of a file path inside a workspace.

    Args:
        path: File path as sent by the client, e.g. ``"reports/q3.xlsx"``.

    Returns:
        The path without trailing or repeated slashes.

    Raises:
        InvalidWorkspacePathError: If the path is empty, starts with ``/``, is too
            long, has ``.`` or ``..`` segments, or contains ``\\`` or control
            characters.
    """
    if path.startswith("/"):
        raise InvalidWorkspacePathError(
            "File path must be relative to the workspace root."
        )
    segments = _segments(path)
    if not segments:
        raise InvalidWorkspacePathError("File path must not be empty.")
    return "/".join(segments)


def _segments(path: str) -> list[str]:
    if len(path) > MAX_PATH_LENGTH:
        raise InvalidWorkspacePathError(
            f"Path must be at most {MAX_PATH_LENGTH} characters."
        )
    if "\\" in path or any(ord(char) < 0x20 or ord(char) == 0x7F for char in path):
        raise InvalidWorkspacePathError(
            "Path must not contain backslashes or control characters."
        )
    segments = [segment for segment in path.split("/") if segment]
    # Reject rather than resolve: an escaping path is a bug or an attack.
    if any(segment in (".", "..") for segment in segments):
        raise InvalidWorkspacePathError("Path must not contain '.' or '..' segments.")
    return segments
