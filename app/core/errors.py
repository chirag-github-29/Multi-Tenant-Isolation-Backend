"""Domain exceptions and error models."""
from typing import Any, Optional


class AppError(Exception):
    """Base application exception."""
    def __init__(self, message: str, status_code: int = 400, details: Optional[Any] = None):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.details = details


class ValidationFailed(AppError):
    def __init__(self, message: str = "Validation failed", details: Optional[Any] = None):
        super().__init__(message=message, status_code=422, details=details)


class AuthenticationFailed(AppError):
    def __init__(self, message: str = "Authentication failed"):
        super().__init__(message=message, status_code=401)


class PermissionDenied(AppError):
    def __init__(self, message: str = "Permission denied"):
        super().__init__(message=message, status_code=403)


class NotFoundError(AppError):
    def __init__(self, message: str = "Resource not found"):
        super().__init__(message=message, status_code=404)


class RateLimitExceeded(AppError):
    def __init__(self, message: str = "Rate limit exceeded", retry_after: int = 60):
        super().__init__(message=message, status_code=429)
        self.retry_after = retry_after


class QuotaExceeded(AppError):
    def __init__(self, message: str = "Monthly quota limit exceeded"):
        super().__init__(message=message, status_code=429)


class ServiceUnavailable(AppError):
    def __init__(self, message: str = "Service temporarily unavailable"):
        super().__init__(message=message, status_code=503)
