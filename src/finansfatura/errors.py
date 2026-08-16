"""Typed exceptions for the Finansfatura API.

Every failed HTTP call raises a :class:`FinansfaturaError` (or a subclass) that
carries the HTTP ``status`` and the parsed ``body`` so callers can branch on the
kind of failure with ``except`` instead of inspecting status codes by hand.

``.retryable`` encodes the API's retry table: ``429``/``5xx`` are worth retrying
with backoff, everything else needs the request fixed first.
"""


class FinansfaturaError(Exception):
    #: retry with increasing backoff, or fix the request first?
    retryable = False

    def __init__(self, status, body, message=None):
        self.status = status
        self.body = body
        super().__init__(message or f"[{status}] {body}")


class ValidationError(FinansfaturaError):
    """400 / 422 — bad request body. ``body["errors"]`` lists the bad fields."""


class AuthError(FinansfaturaError):
    """401 — API key missing, invalid, revoked or expired."""


class InsufficientCredits(FinansfaturaError):
    """402 — not enough credits (kontör) to issue the document."""


class ScopeError(FinansfaturaError):
    """403 — the key lacks the required scope (invoice:read / invoice:write), or
    the endpoint is closed to API keys entirely (ERROR_API_KEY_NOT_ALLOWED)."""


class OnboardingRequired(FinansfaturaError):
    """412 — the company's e-invoice onboarding is not finished. Invoicing fails
    but ``create_order`` still works; the pending sales can be invoiced later."""


class RateLimitError(FinansfaturaError):
    """429 — too many requests. Back off and retry."""

    retryable = True


class ProviderError(FinansfaturaError):
    """5xx — gateway/provider or transient upstream failure. Safe to retry with
    the same Idempotency-Key."""

    retryable = True


_BY_STATUS = {
    400: ValidationError,
    401: AuthError,
    402: InsufficientCredits,
    403: ScopeError,
    412: OnboardingRequired,
    422: ValidationError,
    429: RateLimitError,
}


def error_from_response(status, body):
    cls = _BY_STATUS.get(status)
    if cls is None:
        cls = ProviderError if status >= 500 else FinansfaturaError
    return cls(status, body)
