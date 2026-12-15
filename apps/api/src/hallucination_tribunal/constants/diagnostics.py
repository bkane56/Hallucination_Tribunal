"""Constants for development-only tribunal diagnostics (RH2).

Diagnostics write raw prompts, drafts and claim text to local disk. They are
authorized only for an explicitly configured local development environment.
"""

from enum import Enum


class DiagnosticDenialReason(str, Enum):
    """Why diagnostics were not authorized (never contains raw content)."""

    FLAG_DISABLED = "flag_disabled"
    APP_ENV_NOT_EXPLICIT = "app_env_not_explicit"
    APP_ENV_NOT_ALLOWED = "app_env_not_allowed"
    DEPLOYMENT_INDICATOR = "deployment_indicator"


# Normalized (strip, lowercase) APP_ENV values that may authorize diagnostics.
# APP_ENV must also be provided explicitly; the Settings default does not count.
DIAGNOSTIC_ALLOWED_APP_ENVS = frozenset({"development", "local"})

# Process environment variables set by hosting platforms. Presence of any of
# them, even with an empty value, denies diagnostics. This is defense in depth:
# an unlisted platform is still stopped by the explicit APP_ENV allowlist.
# Names follow each platform's published runtime environment documentation.
DIAGNOSTIC_DEPLOYMENT_INDICATORS: tuple[str, ...] = (
    "VERCEL",
    "VERCEL_ENV",
    "VERCEL_REGION",
    "VERCEL_URL",
    "RENDER",
    "RENDER_SERVICE_ID",
    "RENDER_EXTERNAL_URL",
    "AWS_LAMBDA_FUNCTION_NAME",
    "AWS_EXECUTION_ENV",
    "K_SERVICE",
    "FUNCTIONS_WORKER_RUNTIME",
    "WEBSITE_SITE_NAME",
    "FLY_APP_NAME",
    "DYNO",
    "KUBERNETES_SERVICE_HOST",
)

# Diagnostic artifact storage. An existing directory must already satisfy
# DIAGNOSTIC_DIRECTORY_FORBIDDEN_MODE_BITS == 0; permissions on operator
# configured directories are never changed implicitly.
DIAGNOSTIC_DIRECTORY_MODE = 0o700
DIAGNOSTIC_FILE_MODE = 0o600
DIAGNOSTIC_DIRECTORY_FORBIDDEN_MODE_BITS = 0o077
DIAGNOSTIC_MAX_CREATE_ATTEMPTS = 5

DIAGNOSTIC_PREFIX_REVISION_EXTRACT = "revision_extract"
DIAGNOSTIC_PREFIX_REJECTED_CLAIM = "rejected_claim"
DIAGNOSTIC_PREFIX_REVISION_SEMANTIC = "revision_semantic"

# <prefix>_<sanitized id>_<epoch ms>_<8 hex>.json with no path separators.
DIAGNOSTIC_ARTIFACT_NAME_PATTERN = (
    r"^(revision_extract|rejected_claim|revision_semantic)"
    r"_[A-Za-z0-9_-]{1,64}_\d{1,20}_[0-9a-f]{8}\.json$"
)
