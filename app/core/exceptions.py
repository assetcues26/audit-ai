"""Errors that change the HTTP answer."""


class RequestError(Exception):
    """A bad request (HTTP 400). `message` is a plain sentence for the caller."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class AuditTimeout(Exception):
    """The audit did not finish within AUDIT_TIME_LIMIT_SEC (HTTP 504)."""
