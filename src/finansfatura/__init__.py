"""Finansfatura e-invoice API client."""

from .client import (
    DEFAULT_BASE_URL,
    MAX_STATUS_IDS,
    SANDBOX_BASE_URL,
    FinansfaturaClient,
)
from .errors import (
    AuthError,
    FinansfaturaError,
    InsufficientCredits,
    OnboardingRequired,
    ProviderError,
    RateLimitError,
    ScopeError,
    ValidationError,
)
from .models import Line, Party
from .oauth import (
    AUTHORIZE_BASE_URL,
    DEFAULT_SCOPE,
    SANDBOX_AUTHORIZE_BASE_URL,
    OAuth,
    generate_pkce,
)
from .payload import build_earsiv_payload, build_efatura_payload, build_payload

__version__ = "0.2.0"

__all__ = [
    "FinansfaturaClient",
    "DEFAULT_BASE_URL",
    "SANDBOX_BASE_URL",
    "MAX_STATUS_IDS",
    "OAuth",
    "generate_pkce",
    "AUTHORIZE_BASE_URL",
    "SANDBOX_AUTHORIZE_BASE_URL",
    "DEFAULT_SCOPE",
    "Party",
    "Line",
    "build_payload",
    "build_earsiv_payload",
    "build_efatura_payload",
    "FinansfaturaError",
    "ValidationError",
    "AuthError",
    "InsufficientCredits",
    "ScopeError",
    "OnboardingRequired",
    "RateLimitError",
    "ProviderError",
    "__version__",
]
