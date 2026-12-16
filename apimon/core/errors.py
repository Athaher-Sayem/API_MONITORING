from __future__ import annotations

from typing import Any


class AppError(Exception):
    """Base class for expected application errors with a stable API shape."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        details: Any = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details
        self.headers = headers or {}


class NotFoundError(AppError):
    def __init__(self, entity: str, identifier: Any = None) -> None:
        super().__init__(
            "not_found",
            f"{entity} not found",
            status_code=404,
            details={"entity": entity, "id": str(identifier)} if identifier is not None else None,
        )


class AuthError(AppError):
    def __init__(self, message: str = "Authentication required", code: str = "unauthorized") -> None:
        super().__init__(code, message, status_code=401)


class ForbiddenError(AppError):
    def __init__(self, message: str = "You do not have permission to perform this action", code: str = "forbidden") -> None:
        super().__init__(code, message, status_code=403)


class ConflictError(AppError):
    def __init__(self, code: str, message: str, details: Any = None) -> None:
        super().__init__(code, message, status_code=409, details=details)


class RateLimitError(AppError):
    def __init__(self, message: str = "Too many requests", retry_after: int = 60) -> None:
        super().__init__(
            "rate_limited",
            message,
            status_code=429,
            headers={"Retry-After": str(retry_after)},
        )


def error_envelope(error: AppError, *, request_id: str | None = None) -> dict[str, Any]:
    return {
        "error": {
            "code": error.code,
            "message": error.message,
            "details": error.details,
            "request_id": request_id,
        }
    }
