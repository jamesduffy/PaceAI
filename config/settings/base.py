import os
from pathlib import Path

from dotenv import load_dotenv

# PaceAI repo root
BASE_DIR = Path(__file__).resolve().parent.parent.parent
load_dotenv(BASE_DIR / ".env")

# Points to tpm-agent repo (sibling of PaceAI/) — override via TPM_AGENT_ROOT env var
REPO_ROOT = Path(os.getenv("TPM_AGENT_ROOT", str(BASE_DIR.parent / "tpm-agent")))

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Project apps
    "core",
    "dashboard",
    "meetings",
    "standups",
    "reviews",
    "stories",
    "jira_integration",
    "transcripts",
    "retros",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.user_preferences",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

AUTH_PASSWORD_VALIDATORS = []

LANGUAGE_CODE = "en-us"
TIME_ZONE = "America/New_York"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- Cache ---
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "django_cache",
    }
}

# --- Tasks ---
# ImmediateBackend runs tasks inline in the enqueuing process — the call site
# blocks until the task body finishes. Flip DJANGO_TASKS_BACKEND to a real
# backend (e.g. "django.tasks.backends.database.DatabaseBackend" with a worker)
# to get genuine background execution without touching any call sites.
TASKS = {
    "default": {
        "BACKEND": os.getenv(
            "DJANGO_TASKS_BACKEND",
            "django.tasks.backends.immediate.ImmediateBackend",
        ),
    }
}

# --- Claude API ---
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_SONNET_MODEL = os.getenv("CLAUDE_SONNET_MODEL", "claude-sonnet-4-20250514")
CLAUDE_OPUS_MODEL = os.getenv("CLAUDE_OPUS_MODEL", "claude-opus-4-20250514")

# --- Jira ---
JIRA_BASE_URL = os.getenv("JIRA_BASE_URL", "")
JIRA_USER_EMAIL = os.getenv("JIRA_USER_EMAIL", "")
JIRA_API_TOKEN = os.getenv("JIRA_API_TOKEN", "")
JIRA_PROJECT_KEY = os.getenv("JIRA_PROJECT_KEY", "")
JIRA_SERVICE_FIELD_ID = os.getenv("JIRA_SERVICE_FIELD_ID", "customfield_11905")
JIRA_STORY_POINTS_FIELD_ID = os.getenv("JIRA_STORY_POINTS_FIELD_ID", "customfield_11083")
JIRA_STORY_POINTS_COMMON_FIELD_ID = os.getenv("JIRA_STORY_POINTS_COMMON_FIELD_ID", "customfield_10016")
JIRA_STORY_POINTS_ALT_FIELD_ID = os.getenv("JIRA_STORY_POINTS_ALT_FIELD_ID", "customfield_10028")
JIRA_AC_FIELD_ID = os.getenv("JIRA_AC_FIELD_ID", "customfield_13061")
JIRA_EPIC_LINK_FIELD_ID = os.getenv("JIRA_EPIC_LINK_FIELD_ID", "customfield_10014")

# --- Microsoft Graph (transcript pulling) ---
AZURE_TENANT_ID = os.getenv("AZURE_TENANT_ID", "")
AZURE_CLIENT_ID = os.getenv("AZURE_CLIENT_ID", "")

# --- Logging ---
# Console output in every env; rotating file when LOG_DIR is set (production
# defaults to /var/log/pace/; leave unset in dev to stay console-only).
LOG_DIR = os.getenv("LOG_DIR", "")
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")

_handlers = {
    "console": {
        "class": "logging.StreamHandler",
        "formatter": "standard",
        "level": LOG_LEVEL,
    },
}
_root_handlers = ["console"]

if LOG_DIR:
    os.makedirs(LOG_DIR, exist_ok=True)
    _handlers["file"] = {
        "class": "logging.handlers.RotatingFileHandler",
        "filename": os.path.join(LOG_DIR, "pace.log"),
        "maxBytes": 10 * 1024 * 1024,
        "backupCount": 5,
        "formatter": "standard",
        "level": LOG_LEVEL,
    }
    _root_handlers.append("file")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "standard": {
            "format": "%(asctime)s %(levelname)s %(name)s: %(message)s",
        },
    },
    "handlers": _handlers,
    "root": {"handlers": _root_handlers, "level": LOG_LEVEL},
    "loggers": {
        "django.db.backends": {"level": "WARNING", "propagate": True},
        "httpx": {"level": "WARNING", "propagate": True},
        "httpcore": {"level": "WARNING", "propagate": True},
    },
}
