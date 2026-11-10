class UsernameTakenError(Exception):
    """Raised when creating a user whose username already exists."""


class InvalidUsernameError(ValueError):
    """Raised when a username doesn't satisfy the username policy."""


class InvalidPasswordError(ValueError):
    """Raised when a password doesn't satisfy the password policy."""
