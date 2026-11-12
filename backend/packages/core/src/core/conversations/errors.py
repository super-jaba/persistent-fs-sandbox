class ConversationNotFoundError(LookupError):
    """Raised when no conversation has this id, it belongs to another user, or its
    workspace is being or has been deleted.

    One error for all, so callers can't probe for other users' conversation ids.
    """


class TurnNotFoundError(LookupError):
    """Raised when no turn has this id, or it belongs to another user's
    conversation."""


class TurnInProgressError(Exception):
    """Raised when starting a turn while the conversation already has a starting or
    running one."""


class InvalidTurnTokenError(PermissionError):
    """Raised when a runner call names an unknown turn or session, or its token
    doesn't belong to it."""


class TurnNotActiveError(Exception):
    """Raised when a turn is asked to change but it isn't in the state that allows
    it, e.g. a runner saving to a turn that has already finished.

    A leftover runner that gets this must stop.
    """


class SessionMismatchError(Exception):
    """Raised when a runner reports a Claude session id other than the one already
    stored for the conversation."""


class InvalidSessionIdError(ValueError):
    """Raised when a Claude session id is not a UUID."""


class InvalidPromptError(ValueError):
    """Raised when a prompt is empty or too long."""


class TurnLaunchError(Exception):
    """Raised when a turn's runner couldn't be started in its sandbox."""
