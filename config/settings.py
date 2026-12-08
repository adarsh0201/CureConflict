"""
Django settings for CureConflict project.
"""
from celery.schedules import crontab
from pathlib import Path
import os


from dotenv import load_dotenv

load_dotenv()


# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = os.environ.get(
    "DJANGO_SECRET_KEY",
    "django-insecure-cure-conflict-dev-key-change-in-production-^3!9@d#x",
)

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = os.environ.get("DJANGO_DEBUG", "True").lower() in ("true", "1", "yes")

ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "*").split(",")

# Application definition
INSTALLED_APPS = [
    # Django Core
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Third-Party Apps
    "rest_framework",
    # CureConflict Modular Apps
    "entities.apps.EntitiesConfig",
    "ingestion.apps.IngestionConfig",
    "events.apps.EventsConfig",
    "linking.apps.LinkingConfig",
    "gametheory.apps.GametheoryConfig",
    "prediction.apps.PredictionConfig",
    "api.apps.ApiConfig",
    "conflict_corridor.apps.ConflictCorridorConfig",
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

try:
    import whitenoise  # noqa
    MIDDLEWARE.insert(1, "whitenoise.middleware.WhiteNoiseMiddleware")
except ImportError:
    pass

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "config.context_processors.westphalia_nav_context",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# Database configuration: PostgreSQL with automatic fallback to SQLite
POSTGRES_DB = os.environ.get("DB_NAME", "cureconflict_db")
POSTGRES_USER = os.environ.get("DB_USER", "postgres")
POSTGRES_PASSWORD = os.environ.get("DB_PASSWORD", "Aadarsh@020605")
POSTGRES_HOST = os.environ.get("DB_HOST", "localhost")
POSTGRES_PORT = os.environ.get("DB_PORT", "5432")

force_db = os.environ.get("FORCE_DB", "").lower()

if force_db == "postgres":
    USE_POSTGRES = True
elif force_db == "sqlite":
    USE_POSTGRES = False
else:
    # Auto-detect: probe socket and credentials to ensure PostgreSQL is reachable
    USE_POSTGRES = False
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(1.0)
        sock_check = s.connect_ex((POSTGRES_HOST, int(POSTGRES_PORT)))
        s.close()

        if sock_check == 0:
            import psycopg
            conn = psycopg.connect(
                dbname=POSTGRES_DB,
                user=POSTGRES_USER,
                password=POSTGRES_PASSWORD,
                host=POSTGRES_HOST,
                port=POSTGRES_PORT,
                connect_timeout=2,
            )
            conn.close()
            USE_POSTGRES = True
    except Exception:
        USE_POSTGRES = False

if USE_POSTGRES:
    USE_POSTGIS = os.environ.get("USE_POSTGIS", "False").lower() in ("true", "1", "yes")
    if USE_POSTGIS and "django.contrib.gis" not in INSTALLED_APPS:
        INSTALLED_APPS.append("django.contrib.gis")

    DATABASES = {
        "default": {
            "ENGINE": (
                "django.contrib.gis.db.backends.postgis"
                if USE_POSTGIS
                else "django.db.backends.postgresql"
            ),
            "NAME": POSTGRES_DB,
            "USER": POSTGRES_USER,
            "PASSWORD": POSTGRES_PASSWORD,
            "HOST": POSTGRES_HOST,
            "PORT": POSTGRES_PORT,
            "CONN_MAX_AGE": 60,
        }
    }
else:
    USE_POSTGIS = False
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
            "OPTIONS": {
                "timeout": 30,
            },
        }
    }

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

# Authentication redirects (Westphalia UI-A2)
LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/explore/"
LOGOUT_REDIRECT_URL = "/"

# Internationalization
LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

# Static files (CSS, JavaScript, Images)
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [
    BASE_DIR / "static",
]

# Default primary key field type
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Django REST Framework
REST_FRAMEWORK = {
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
        "rest_framework.renderers.BrowsableAPIRenderer",
    ],
}

# Celery Configuration
CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "redis://localhost:6379/0")
CELERY_RESULT_BACKEND = os.environ.get("CELERY_RESULT_BACKEND", "redis://localhost:6379/0")

# Redis Cache Configuration (DB 1 isolated from Celery DB 0; safe runtime fallback in api/cache_utils.py)
_default_redis_cache_url = (
    CELERY_BROKER_URL.rsplit("/", 1)[0] + "/1"
    if CELERY_BROKER_URL.startswith(("redis://", "rediss://"))
    else "redis://localhost:6379/1"
)
REDIS_CACHE_URL = os.environ.get("REDIS_CACHE_URL", _default_redis_cache_url)
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_CACHE_URL,
        "KEY_PREFIX": "cc_p11",
        "TIMEOUT": 300,
        "OPTIONS": {
            "socket_connect_timeout": 1,
            "socket_timeout": 1,
        },
    }
}

# Neo4j Knowledge Graph Configuration (runs alongside PostgreSQL)
NEO4J_URI = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USER = os.environ.get("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.environ.get("NEO4J_PASSWORD", "cureconflict_neo4j")

# Provisional Unrest Meter & Temporal Snapshot Configuration
UNREST_STRUCTURAL_WEIGHT = float(os.environ.get("UNREST_STRUCTURAL_WEIGHT", "0.60"))
UNREST_EVENT_WEIGHT = float(os.environ.get("UNREST_EVENT_WEIGHT", "0.40"))
UNREST_GDELT_WINDOW_DAYS = int(os.environ.get("UNREST_GDELT_WINDOW_DAYS", "30"))
MAX_SNAPSHOT_AGE_YEARS = int(os.environ.get("MAX_SNAPSHOT_AGE_YEARS", "150"))
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_ALWAYS_EAGER = os.environ.get("CELERY_TASK_ALWAYS_EAGER", "False").lower() in ("true", "1", "yes")

CELERY_BEAT_SCHEDULE = {
    "ingest-rss-every-30-minutes": {
        "task": "ingestion.tasks.ingest_rss_task",
        "schedule": crontab(minute="*/30"),
    },
    "ingest-gdelt-every-hour": {
        "task": "ingestion.tasks.ingest_gdelt_task",
        "schedule": crontab(minute=0),
    },
    "compute-equilibria-every-2-hours": {
        "task": "gametheory.tasks.compute_all_equilibria_task",
        "schedule": crontab(minute=15, hour="*/2"),
    },
    "index-precedents-every-hour": {
        "task": "linking.tasks.index_event_precedents_task",
        "schedule": crontab(minute=45),
    },
    "train-risk-model-daily": {
        "task": "prediction.tasks.train_prediction_pipeline_task",
        "schedule": crontab(minute=0, hour=3),
    },
    "refresh-unrest-meters-every-7-days": {
        "task": "prediction.tasks.refresh_all_unrest_meters_task",
        "schedule": crontab(minute=30, hour=2, day_of_week="sunday"),
    },
    "daily-ingestion-coverage-audit": {
        "task": "ingestion.tasks.daily_coverage_audit_task",
        "schedule": crontab(minute=15, hour=0),
    },
    # Phase A10.1 — Justified recurring schedules for credential-ready, live-verified public providers
    # (Existing GDELT/RSS schedules above are preserved untouched; uncredentialed providers remain unscheduled.)
    "ingest-un-digital-library-every-6-hours": {
        "task": "conflict_corridor.run_external_provider_ingestion",
        "schedule": crontab(minute=20, hour="*/6"),
        "kwargs": {"provider_id": "un_digital_library", "limit": 20, "run_mode": "CONTINUOUS"},
    },
    "ingest-world-bank-weekly": {
        "task": "conflict_corridor.run_external_provider_ingestion",
        "schedule": crontab(minute=40, hour=4, day_of_week="monday"),
        "kwargs": {"provider_id": "world_bank_v2", "limit": 10, "run_mode": "CONTINUOUS"},
    },
}
