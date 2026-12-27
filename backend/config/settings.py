import os
from pathlib import Path

import dj_database_url

BASE_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = BASE_DIR.parent


def _load_dotenv(path: Path):
    """Minimal .env loader so local development needs no extra package."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


_load_dotenv(ROOT_DIR / ".env")

SECRET_KEY = os.environ.get("SECRET_KEY", "dev-insecure-secret-change-me-tomato-live")
DEBUG = os.environ.get("DEBUG", "true").lower() in ("1", "true", "yes")
ALLOWED_HOSTS = [h.strip() for h in os.environ.get("ALLOWED_HOSTS", "*").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "rest_framework",
    "drf_spectacular",
    "tomato.apps.TomatoConfig",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "tomato.middleware.RequestContextMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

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
            ],
        },
    },
]

DATA_DIR = Path(os.environ.get("DATA_DIR", str(BASE_DIR)))
DATA_DIR.mkdir(parents=True, exist_ok=True)

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
if DATABASE_URL:
    db_config = dj_database_url.parse(DATABASE_URL, conn_max_age=60, conn_health_checks=True)
    # Timeout a dead DB host instead of waiting on the OS connect timeout (~30s+).
    db_options = dict(db_config.get("OPTIONS") or {})
    db_options.setdefault("connect_timeout", 5)
    db_config["OPTIONS"] = db_options
    # Neon's pooled endpoint (host contains "-pooler") uses PgBouncer in transaction
    # mode, which needs server-side cursors turned off.
    if "-pooler" in DATABASE_URL or "pgbouncer" in DATABASE_URL:
        db_config["DISABLE_SERVER_SIDE_CURSORS"] = True
    DATABASES = {"default": db_config}
else:
    sqlite_path = Path(os.environ.get("SQLITE_PATH", str(DATA_DIR / "tomato_live.sqlite3")))
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": str(sqlite_path),
            # IMMEDIATE makes concurrent writers wait instead of failing with "database is locked".
            "OPTIONS": {"timeout": 30, "transaction_mode": "IMMEDIATE"},
        }
    }

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "tomato-live-rate-limit",
    }
}

AUTH_USER_MODEL = "tomato.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 6}},
]
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [p for p in [BASE_DIR / "frontend_dist"] if p.exists()]
WHITENOISE_USE_FINDERS = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["tomato.auth.JWTAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "EXCEPTION_HANDLER": "tomato.errors.api_exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "UNAUTHENTICATED_USER": None,
    "UNAUTHENTICATED_TOKEN": None,
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Tomato Live API",
    "DESCRIPTION": (
        "Order dispatch and live tracking backend for Tomato. "
        "JWT auth, idempotent orders, async dispatch queue, rider locations, SSE tracking, "
        "signed payment webhooks and grounded AI support."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
}

CORS_ALLOW_ALL_ORIGINS = True
CORS_ALLOW_HEADERS = [
    "accept",
    "authorization",
    "content-type",
    "idempotency-key",
    "x-signature",
    "x-requested-with",
]

# ---- Tomato Live domain settings (all tunable by environment) ----
JWT_SECRET = os.environ.get("JWT_SECRET", SECRET_KEY)
JWT_TTL_SECONDS = int(os.environ.get("JWT_TTL_SECONDS", str(7 * 24 * 3600)))

OFFER_TIMEOUT_SECONDS = int(os.environ.get("OFFER_TIMEOUT_SECONDS", "30"))
OFFER_RETRY_COOLDOWN_SECONDS = int(os.environ.get("OFFER_RETRY_COOLDOWN_SECONDS", "30"))
RIDER_OFFLINE_SECONDS = int(os.environ.get("RIDER_OFFLINE_SECONDS", "60"))
DISPATCH_RADIUS_METERS = float(os.environ.get("DISPATCH_RADIUS_METERS", "10000"))
DISPATCH_RETRY_SECONDS = float(os.environ.get("DISPATCH_RETRY_SECONDS", "1.5"))
RIDER_SPEED_MPS = float(os.environ.get("RIDER_SPEED_MPS", "5.5"))  # ~20 km/h
RIDER_VERTICAL_MPS = float(os.environ.get("RIDER_VERTICAL_MPS", "1.5"))

PAYMENT_WEBHOOK_SECRET = os.environ.get("PAYMENT_WEBHOOK_SECRET", "whsec_aiopen_r2_test")
PAYMENT_WEBHOOK_TOLERANCE_SECONDS = int(os.environ.get("PAYMENT_WEBHOOK_TOLERANCE_SECONDS", "300"))

ENABLE_EVAL = os.environ.get("ENABLE_EVAL", "true").lower() in ("1", "true", "yes")
RUN_EMBEDDED_WORKER = os.environ.get("RUN_EMBEDDED_WORKER", "true").lower() in ("1", "true", "yes")
WORKER_POLL_SECONDS = float(os.environ.get("WORKER_POLL_SECONDS", "1.0"))
DISABLE_WORKER = os.environ.get("DISABLE_WORKER", "").lower() in ("1", "true", "yes")

SLA_PICKUP_SECONDS = int(os.environ.get("SLA_PICKUP_SECONDS", str(15 * 60)))
SLA_DELIVERY_SECONDS = int(os.environ.get("SLA_DELIVERY_SECONDS", str(45 * 60)))

ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"simple": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "simple"}},
    "root": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO")},
    "loggers": {
        "django.request": {"handlers": ["console"], "level": "ERROR", "propagate": False},
        "tomato": {"handlers": ["console"], "level": os.environ.get("LOG_LEVEL", "INFO"), "propagate": False},
    },
}
