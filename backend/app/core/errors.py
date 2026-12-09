"""Domain errors raised by services and mapped to HTTP responses in app.main."""


class DomainError(Exception):
    status_code = 400

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


class NotFoundError(DomainError):
    status_code = 404


class ConflictError(DomainError):
    """State conflict: duplicate, illegal status transition, already received, ..."""

    status_code = 409


class InsufficientStockError(ConflictError):
    def __init__(self, detail: str, available: int):
        super().__init__(detail)
        self.available = available


class BusinessValidationError(DomainError):
    """Input is well-formed but violates a business rule (e.g. batch missing for a medicine)."""

    status_code = 422


class MLIntegrationError(DomainError):
    """The ML component failed or returned an invalid response."""

    status_code = 502


class AuthenticationError(DomainError):
    """Not logged in, session expired, or wrong email/password."""

    status_code = 401


class PermissionDeniedError(DomainError):
    """Logged in, but the role may not do this."""

    status_code = 403


class TooManyAttemptsError(DomainError):
    status_code = 429

    def __init__(self, detail: str, retry_after: int):
        super().__init__(detail)
        self.retry_after = retry_after


class StaleVersionError(ConflictError):
    """Optimistic locking: the record was changed by someone else since it was read."""
