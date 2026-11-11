class WorkspaceNotFoundError(LookupError):
    """Raised when no workspace has this id, or it belongs to another user.

    One error for both, so callers can't probe for other users' workspace ids.
    """


class WorkspaceFileNotFoundError(LookupError):
    """Raised when no file exists at the requested path in the workspace."""


class InvalidWorkspacePathError(ValueError):
    """Raised when a path is empty where a file is needed, absolute, or escapes the
    workspace."""
