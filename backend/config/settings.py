"""
Django settings for CertiWatch.

CertiWatch is a Government Certificate & Compliance Expiry Management
System. This settings file is intentionally kept simple: standard Django
session authentication (no roles/permission tiers), local media storage
(no cloud storage), and PostgreSQL as the database.
"""

import logging
import os
from pathlib import Path
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')

_TRUE_VALUES = {'true', '1', 'yes', 'on'}
_FALSE_VALUES = {'false', '0', 'no', 'off', ''}


def env_bool(name, default):
    """Read an env var as a real bool. true/1/yes/on -> True and
    false/0/no/off/empty -> False (any case, whitespace trimmed); unset ->
    default. Anything else is a config mistake and fails loudly rather
    than being silently treated as truthy/falsy."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in _TRUE_VALUES:
        return True
    if value in _FALSE_VALUES:
        return False
    raise ImproperlyConfigured(
        f'{name}={raw!r} is not a valid boolean. Use true/false, 1/0, yes/no or on/off.'
    )


# ---------------------------------------------------------------------------
# Core
# ---------------------------------------------------------------------------

def env_list(name, default):
    """Comma-separated env var -> list of non-empty, trimmed strings."""
    return [item.strip() for item in os.environ.get(name, default).split(',') if item.strip()]


DEV_SECRET_KEY = 'dev-only-insecure-key'
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', '').strip() or DEV_SECRET_KEY
# Safe default: production mode unless .env explicitly says DJANGO_DEBUG=True.
DEBUG = env_bool('DJANGO_DEBUG', False)

if not DEBUG and SECRET_KEY == DEV_SECRET_KEY:
    raise ImproperlyConfigured(
        'DJANGO_SECRET_KEY is missing (or still the development default) while DJANGO_DEBUG is False. '
        'Set a long random DJANGO_SECRET_KEY in backend/.env '
        '(deploy/windows/generate-env.ps1 creates one), or set DJANGO_DEBUG=True for local development.'
    )

# The whole system runs on one PC and is only used from that PC's browser.
ALLOWED_HOSTS = env_list('DJANGO_ALLOWED_HOSTS', 'localhost,127.0.0.1')

# ---------------------------------------------------------------------------
# Data folder (uploaded documents, logs, backups, cache)
# Dev default: backend/data. On the client PC: C:\CertiWatchData.
# ---------------------------------------------------------------------------

DATA_DIR = Path(os.environ.get('CERTIWATCH_DATA_DIR', '').strip() or (BASE_DIR / 'data'))
MEDIA_ROOT = DATA_DIR / 'media'
LOG_DIR = DATA_DIR / 'logs'
BACKUP_DIR = DATA_DIR / 'backups'
CACHE_DIR = DATA_DIR / 'cache'
for _folder in (MEDIA_ROOT, LOG_DIR, BACKUP_DIR, CACHE_DIR):
    _folder.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',

    'rest_framework',
    'corsheaders',

    'accounts',
    'certificates',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    # Serves Django admin's static files (STATIC_ROOT) under waitress.
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'config.middleware.NoCacheApiMiddleware',
]

ROOT_URLCONF = 'config.urls'

# The API deliberately uses URLs with no trailing slash (see accounts/urls.py
# and certificates/urls.py) because the Next.js dev proxy strips trailing
# slashes before forwarding requests, and Django's default APPEND_SLASH
# redirect can't preserve POST data across that redirect. Turning it off
# avoids that failure mode entirely for any future endpoint too.
APPEND_SLASH = False

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'
ASGI_APPLICATION = 'config.asgi.application'

# ---------------------------------------------------------------------------
# Database (PostgreSQL)
# ---------------------------------------------------------------------------

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.environ.get('DB_NAME', 'certiwatch'),
        'USER': os.environ.get('DB_USER', 'certiwatch'),
        'PASSWORD': os.environ.get('DB_PASSWORD', 'certiwatch'),
        'HOST': os.environ.get('DB_HOST', 'localhost'),
        'PORT': os.environ.get('DB_PORT', '5432'),
    }
}

# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

AUTH_USER_MODEL = 'accounts.User'

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# ---------------------------------------------------------------------------
# I18N
# ---------------------------------------------------------------------------

LANGUAGE_CODE = 'en-us'
# All business dates ("today", days left, reminder due dates) are computed in
# this zone via django.utils.timezone.localdate().
TIME_ZONE = os.environ.get('DJANGO_TIME_ZONE', 'Asia/Riyadh')
USE_I18N = True
USE_TZ = True

# ---------------------------------------------------------------------------
# Static & Media (local server storage only — no S3/cloud)
# ---------------------------------------------------------------------------

STATIC_URL = 'static/'
# Filled by `manage.py collectstatic` (Django admin CSS/JS), served by WhiteNoise.
STATIC_ROOT = BASE_DIR / 'staticfiles'
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedStaticFilesStorage'},
}

# Uploaded documents live in MEDIA_ROOT (see DATA_DIR above). They are NOT
# served at a public /media/ URL: only through the logged-in-only
# /api/certificates/{id}/document and /api/renewals/{id}/document endpoints.
MEDIA_URL = '/media/'

# Largest accepted document upload, in MB.
CERTIWATCH_MAX_UPLOAD_MB = int(os.environ.get('CERTIWATCH_MAX_UPLOAD_MB', '10'))

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# ---------------------------------------------------------------------------
# CORS / CSRF
# The browser talks to the Next.js site (localhost:3000), which proxies
# /api/* to Django on 127.0.0.1:8000, so requests are same-origin. These
# lists only need the site's own origins.
# ---------------------------------------------------------------------------

FRONTEND_ORIGINS = env_list(
    'FRONTEND_ORIGINS',
    os.environ.get('FRONTEND_ORIGIN', '').strip() or 'http://localhost:3000,http://127.0.0.1:3000',
)
FRONTEND_ORIGIN = FRONTEND_ORIGINS[0]

CORS_ALLOWED_ORIGINS = FRONTEND_ORIGINS
CORS_ALLOW_CREDENTIALS = True

CSRF_TRUSTED_ORIGINS = FRONTEND_ORIGINS

# ---------------------------------------------------------------------------
# Cookies, sessions and browser security headers
# ---------------------------------------------------------------------------

# The site is plain http on localhost (it is never reachable from another
# computer), so "Secure" cookies would never be sent by the browser and
# login would break. Traffic never leaves this PC, so this is intentional.
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_AGE = int(os.environ.get('DJANGO_SESSION_HOURS', '12')) * 60 * 60
X_FRAME_OPTIONS = 'SAMEORIGIN'
SECURE_CONTENT_TYPE_NOSNIFF = True

# Login limit: after LOGIN_MAX_ATTEMPTS wrong passwords for the same email
# within LOGIN_LOCKOUT_MINUTES, that email is locked for LOGIN_LOCKOUT_MINUTES.
LOGIN_MAX_ATTEMPTS = int(os.environ.get('LOGIN_MAX_ATTEMPTS', '5'))
LOGIN_LOCKOUT_MINUTES = int(os.environ.get('LOGIN_LOCKOUT_MINUTES', '15'))

# File-based cache (login attempt counters, daily status refresh marker).
# Shared by every waitress thread and by management commands; no database.
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.filebased.FileBasedCache',
        'LOCATION': str(CACHE_DIR),
    }
}

# ---------------------------------------------------------------------------
# Logging: console + rotating file DATA_DIR/logs/app.log (5 MB x 5 files)
# ---------------------------------------------------------------------------

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'standard': {'format': '%(asctime)s %(levelname)s [%(name)s] %(message)s'},
    },
    'handlers': {
        'console': {'class': 'logging.StreamHandler', 'formatter': 'standard'},
        'file': {
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': str(LOG_DIR / 'app.log'),
            'maxBytes': 5 * 1024 * 1024,
            'backupCount': 5,
            'encoding': 'utf-8',
            'formatter': 'standard',
            'delay': True,
        },
    },
    'root': {'handlers': ['console', 'file'], 'level': 'WARNING'},
    'loggers': {
        'django': {'handlers': ['console', 'file'], 'level': 'WARNING', 'propagate': False},
        # App events (logins, lockouts, users, uploads, reminder summaries):
        # file only, so command output (e.g. reminders.log) isn't duplicated.
        'certiwatch': {'handlers': ['file'], 'level': 'INFO', 'propagate': False},
    },
}

# ---------------------------------------------------------------------------
# Django REST Framework
# ---------------------------------------------------------------------------

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 20,
}

# ---------------------------------------------------------------------------
# CertiWatch business rules
# ---------------------------------------------------------------------------

# NOTE: the expiring_soon threshold used to be a single global setting
# here. It's now per-certificate (Certificate.alert_days_before), set
# and edited individually on each certificate, so there's no global
# value to configure anymore.

# ---------------------------------------------------------------------------
# Email (used by the `check_reminders` management command)
# ---------------------------------------------------------------------------

EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST = os.environ.get('EMAIL_HOST', '').strip()
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '587'))
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', '').strip()
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')
EMAIL_USE_TLS = env_bool('EMAIL_USE_TLS', True)
EMAIL_USE_SSL = env_bool('EMAIL_USE_SSL', False)
if EMAIL_USE_TLS and EMAIL_USE_SSL:
    # Django refuses to send with both on, so every email would fail.
    logging.getLogger(__name__).warning(
        'EMAIL_USE_TLS and EMAIL_USE_SSL are both True, but only one can be on '
        '- every email send will fail. Use port 587 with EMAIL_USE_TLS=True, '
        'or port 465 with EMAIL_USE_SSL=True and EMAIL_USE_TLS=False.'
    )
EMAIL_TIMEOUT = int(os.environ.get('EMAIL_TIMEOUT', '20'))
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', EMAIL_HOST_USER or 'noreply@certiwatch.local').strip()
SERVER_EMAIL = DEFAULT_FROM_EMAIL

# Public address of the frontend, used for the "View certificate" link in
# alert emails. Defaults to the first frontend origin above.
FRONTEND_BASE_URL = os.environ.get('FRONTEND_BASE_URL', FRONTEND_ORIGIN).strip().rstrip('/')
