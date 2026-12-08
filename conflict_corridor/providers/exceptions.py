"""Phase A10.2 — Typed exceptions for external intelligence provider connectors."""
from __future__ import annotations


class ProviderError(Exception):
    """Base error for external provider connectors."""

    error_code = "PROVIDER_ERROR"


class CredentialsMissingError(ProviderError):
    error_code = "CREDENTIALS_MISSING"


class AuthenticationError(ProviderError):
    error_code = "AUTHENTICATION_FAILED"


class RateLimitError(ProviderError):
    error_code = "RATE_LIMITED"


class SSRFBlockedError(ProviderError):
    error_code = "SSRF_HOST_NOT_ALLOWED"


class PayloadTooLargeError(ProviderError):
    error_code = "RESPONSE_TOO_LARGE"


class SchemaValidationError(ProviderError):
    error_code = "INVALID_PROVIDER_SCHEMA"


class UpstreamTimeoutError(ProviderError):
    error_code = "UPSTREAM_TIMEOUT"
