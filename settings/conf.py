"""Secrets from .env and settings of third-party libraries."""

from datetime import timedelta

from celery.schedules import crontab
from decouple import config

SECRET_KEY: str = config("COLLAB_SECRET_KEY", cast=str)
ENV_ID: str = config("COLLAB_ENV_ID", cast=str)
ADMIN_URL: str = config("COLLAB_ADMIN_URL", default="admin/", cast=str)
REDIS_URL: str = config("COLLAB_REDIS_URL", cast=str)

# --------Django REST FRAMEWORK--------------------

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
    "DEFAULT_PAGINATION_CLASS": "apps.abstracts.pagination.CustomPageNumberPagination",
    "PAGE_SIZE": 10,
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

# --------- DRF SPECTACULAR (Swagger) -----------

SPECTACULAR_SETTINGS = {
    "TITLE": "CollabHub API",
    "DESCRIPTION": "Businessуы find bloggers, agree on contracts and track posts.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
}

# --------SIMPLE JWT--------------------

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=30),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=1),
    "SIGNING_KEY": SECRET_KEY,
    "AUTH_HEADER_TYPES": ("JWT",),
}

# --------Redis cache--------------------

CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": REDIS_URL,
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
        },
    }
}

# -------- Celery --------------------
CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_BEAT_SCHEDULE = {
    "users-cleanup-unverified-users": {
        "task": "users.cleanup_unverified_users",
        "schedule": crontab(hour=3, minute=0),
    },
    "collaborations-expire-stale": {
        "task": "collaborations.expire_stale_collaborations",
        "schedule": crontab(hour=3, minute=10),
    },
    "deliverables-snapshot-stats": {
        "task": "deliverables.snapshot_deliverable_stats",
        "schedule": crontab(hour=3, minute=30),
    },
    "close-expired-campaigns-every-night": {
        "task": "campaigns.close_expired_campaigns",
        "schedule": crontab(hour=4, minute=0),
    },
    "contracts-remind-deadlines": {
        "task": "contracts.remind_contract_deadlines",
        "schedule": crontab(hour=9, minute=0),
    },
}


# ------------EMAIL-----------------

EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
DEFAULT_FROM_EMAIL = "noreply@collabhub.local"
