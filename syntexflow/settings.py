from django.db.backends.base.base import BaseDatabaseWrapper

BaseDatabaseWrapper.check_database_version_supported = lambda self: None

from django.db.backends.mysql.features import DatabaseFeatures as _MySQLDatabaseFeatures

_MySQLDatabaseFeatures.has_native_uuid_field = False

from datetime import datetime as _tz_dt
from datetime import timezone as _tz_utc
from zoneinfo import ZoneInfo as _ZoneInfo

from django.conf import settings as _dj_settings
from django.db.backends.mysql.operations import (
    DatabaseOperations as _MySQLOperations,
)


def _stable_utc_offset(tzname):
    """'+03:00' for a zone whose UTC offset does not change this year, else None."""
    if not tzname:
        return None
    try:
        zone = _ZoneInfo(tzname)
    except (KeyError, ValueError, TypeError):
        return None
    year = _tz_dt.now(_tz_utc.utc).year
    jan = _tz_dt(year, 1, 1, tzinfo=zone).utcoffset()
    jul = _tz_dt(year, 7, 1, tzinfo=zone).utcoffset()
    if jan is None or jan != jul:
        return None
    total = int(jan.total_seconds())
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    return f"{sign}{total // 3600:02d}:{(total % 3600) // 60:02d}"


_orig_convert_sql_to_tz = _MySQLOperations._convert_sql_to_tz


def _convert_sql_to_tz_with_offsets(self, sql, params, tzname):
    if tzname and _dj_settings.USE_TZ and self.connection.timezone_name != tzname:
        source = _stable_utc_offset(self.connection.timezone_name)
        target = _stable_utc_offset(tzname)
        if source and target:
            return f"CONVERT_TZ({sql}, %s, %s)", (*params, source, target)
    return _orig_convert_sql_to_tz(self, sql, params, tzname)


_MySQLOperations._convert_sql_to_tz = _convert_sql_to_tz_with_offsets

import os
import socket
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent


def get_env_var(key, default=None, mandatory=False):
    value = os.environ.get(key)
    if value is not None:
        return value
    if mandatory:
        raise ImproperlyConfigured(f"Required environment variable '{key}' is not set.")
    return default


def get_lan_ip():
    """Best-effort detection of this machine's LAN IP address."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("1.1.1.1", 80))
            return s.getsockname()[0]
        finally:
            s.close()
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return None


def get_env_list(key, default):
    """Return a comma separated env var as a list; empty/unset -> default."""
    raw = get_env_var(key) or ""
    items = [i.strip() for i in raw.split(",") if i.strip()]
    return items or list(default)


LAN_IP = get_lan_ip()
APP_PORT = get_env_var("APP_PORT", "8000")


# -----------------------------------------------------------------
# Security
# -----------------------------------------------------------------
SECRET_KEY = get_env_var("SECRET_KEY", mandatory=True)

DEBUG = False

# Plain HTTP on a local network: set LAN_HTTP=True to never force HTTPS
# redirects / secure cookies. Production (PythonAnywhere) keeps the secure
# default - the LAN .env already opts in explicitly.
LAN_HTTP = get_env_var("LAN_HTTP", "False") == "True"

# PythonAnywhere site host(s). Both spellings are accepted because the
# production domain has been used both ways - override with PA_HOSTS.
PA_HOSTS = get_env_list(
    "PA_HOSTS",
    ["stewaartmilton666.pythonanywhere.com", "stewartmilton666.pythonanywhere.com"],
)
PA_HOST = PA_HOSTS[0]

_default_origins = [f"http://localhost:{APP_PORT}", f"http://127.0.0.1:{APP_PORT}"]
if LAN_IP:
    _default_origins.append(f"http://{LAN_IP}:{APP_PORT}")
_default_origins += [f"https://{host}" for host in PA_HOSTS]

ALLOWED_HOSTS = get_env_list(
    "ALLOWED_HOSTS",
    ["localhost", "127.0.0.1", "0.0.0.0", "[::1]"]
    + ([LAN_IP] if LAN_IP else [])
    + PA_HOSTS,
)

CSRF_TRUSTED_ORIGINS = get_env_list(
    "CSRF_TRUSTED_ORIGINS",
    _default_origins,
)

# Auto-enable HTTPS security in production (DEBUG=False), keep plain http locally
SECURE_SSL_REDIRECT = (
    get_env_var("SECURE_SSL_REDIRECT", str(not DEBUG and not LAN_HTTP)) == "True"
)
SESSION_COOKIE_SECURE = (
    get_env_var("SESSION_COOKIE_SECURE", str(not DEBUG and not LAN_HTTP)) == "True"
)
CSRF_COOKIE_SECURE = (
    get_env_var("CSRF_COOKIE_SECURE", str(not DEBUG and not LAN_HTTP)) == "True"
)
SECURE_HSTS_SECONDS = int(
    get_env_var(
        "SECURE_HSTS_SECONDS", "0" if LAN_HTTP else ("31536000" if not DEBUG else "0")
    )
)
SECURE_HSTS_INCLUDE_SUBDOMAINS = (
    get_env_var("SECURE_HSTS_INCLUDE_SUBDOMAINS", str(not DEBUG and not LAN_HTTP))
    == "True"
)
SECURE_HSTS_PRELOAD = (
    get_env_var("SECURE_HSTS_PRELOAD", str(not DEBUG and not LAN_HTTP)) == "True"
)
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_BROWSER_XSS_FILTER = (
    get_env_var("SECURE_BROWSER_XSS_FILTER", str(not DEBUG)) == "True"
)
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
X_FRAME_OPTIONS = "DENY"

# Custom error handlers
handler400 = "core.views.bad_request"
handler403 = "core.views.permission_denied"
handler404 = "core.views.page_not_found"
handler500 = "core.views.server_error"

# MariaDB cannot create conditional unique constraints (allauth's
# EmailAddress model asks for one) - skip that check instead of warning.
SILENCED_SYSTEM_CHECKS = ["models.W036"]


# -----------------------------------------------------------------
# Application list
# -----------------------------------------------------------------
INSTALLED_APPS = [
    "unfold",
    "unfold.contrib.filters",
    "unfold.contrib.forms",
    "unfold.contrib.inlines",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "crispy_forms",
    "crispy_bootstrap5",
    "allauth",
    "allauth.account",
    "allauth.socialaccount.providers.google",
    "django.contrib.humanize",
    "dbbackup",
    "pwa",
    "accounts",
    "core",
    "inventory",
    "purchases",
    "sales",
    "finance",
    "chatting",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "core.middleware.CompanyMiddleware",
    "accounts.middleware.CashierFinanceOnlyMiddleware",
    "accounts.middleware.AuditorReadOnlyMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "accounts.middleware.ActivityLogMiddleware",
]

ROOT_URLCONF = "syntexflow.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": DEBUG,  # cached template loader is used in production
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.system_settings",
                "core.context_processors.user_permissions",
                "core.context_processors.company_nav",
                "inventory.context_processors.stock_alert_counts",
                "chatting.context_processors.unread_notifications",
            ],
            **(
                {}
                if DEBUG
                else {
                    "loaders": [
                        (
                            "django.template.loaders.cached.Loader",
                            [
                                "django.template.loaders.filesystem.Loader",
                                "django.template.loaders.app_directories.Loader",
                            ],
                        ),
                    ]
                }
            ),
        },
    },
]

WSGI_APPLICATION = "syntexflow.wsgi.application"

# OFFLINE FOR DEVELOPMENT DATA_BASE SETTINGS
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": "syntexflow",
        "USER": "agent_user",
        "PASSWORD": "your-new-password",
        "HOST": "localhost",
        "PORT": "3306",
        "OPTIONS": {
            "charset": "utf8mb4",
        },
    }
}

# ========================== FOR PRODUCTION ====================================
# DATABASES = {
#     'default': {
#         'ENGINE': 'django.db.backends.mysql',
#         'NAME': 'stewartmilton666$syntexflow_db',
#         'USER': 'stewartmilton666',
#         'PASSWORD': 'stewart*186#',
#         'HOST': 'stewartmilton666.mysql.pythonanywhere-services.com',
#         'PORT': 3306,
#         'CONN_MAX_AGE': 60,
#         'CONN_HEALTH_CHECKS': True,
#         'OPTIONS': {
#             'init_command': "SET sql_mode='STRICT_TRANS_TABLES'",
#             'charset': 'utf8mb4',
#             'connect_timeout': 10,
#         },
#     }
# }


# ========================== BACKUP SETTING ====================================

BACKUP_DIR = get_env_var("DBBACKUP_BACKUP_DIR", str(BASE_DIR / "syntexflow_backups"))
DUMP_CMD = get_env_var("DBBACKUP_DUMP_CMD", "mysqldump")

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        # Manifest storage hashes filenames so WHITENOISE_MAX_AGE=1y is safe
        # (deploys invalidate caches automatically).
        "BACKEND": get_env_var(
            "STATICFILES_BACKEND",
            "whitenoise.storage.CompressedManifestStaticFilesStorage",
        ),
    },
    "dbbackup": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {
            "location": BACKUP_DIR,
        },
    },
}

DBBACKUP_CONNECTORS = {
    "default": {
        "CONNECTOR": "dbbackup.db.mysql.MysqlDumpConnector",
        "DUMP_CMD": DUMP_CMD,
    }
}

# ==============================================================================

# Custom User Model
AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"
    },
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Internationalization
LANGUAGE_CODE = "en-us"
TIME_ZONE = "Africa/Dar_es_Salaam"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = os.path.join(BASE_DIR, "staticfiles")
STATICFILES_DIRS = [os.path.join(BASE_DIR, "static")]

# Long browser cache for static files (hashed files are immutable)
WHITENOISE_MAX_AGE = 31536000

MEDIA_URL = "/media/"
MEDIA_ROOT = os.path.join(BASE_DIR, "media")

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "sales:pos_table"
LOGOUT_REDIRECT_URL = "accounts:login"

LOG_FILE = get_env_var("DJANGO_LOG_FILE", str(BASE_DIR / "django_errors.log"))

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "[{asctime}] {levelname} {name} {message}",
            "style": "{",
        },
    },
    "handlers": {
        "file": {
            "level": "ERROR",
            "class": "logging.FileHandler",
            "filename": LOG_FILE,
            "formatter": "verbose",
        },
        # Visible in the PythonAnywhere "Error log" page.
        "console": {
            "level": "ERROR",
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
    },
    "loggers": {
        "django": {
            "handlers": ["file", "console"],
            "level": "ERROR",
            "propagate": True,
        },
        "sales": {
            "handlers": ["file", "console"],
            "level": "ERROR",
            "propagate": True,
        },
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Crispy Forms
CRISPY_ALLOWED_TEMPLATE_PACKS = "bootstrap5"
CRISPY_TEMPLATE_PACK = "bootstrap5"

# =============================================================================
# Google OAuth
# =============================================================================
GOOGLE_OAUTH_CLIENT_ID = get_env_var("GOOGLE_OAUTH_CLIENT_ID", "")
GOOGLE_OAUTH_CLIENT_SECRET = get_env_var("GOOGLE_OAUTH_CLIENT_SECRET", "")
GOOGLE_OAUTH_REDIRECT_URI = get_env_var(
    "GOOGLE_OAUTH_REDIRECT_URI",
    f"https://{PA_HOST}/accounts/google/callback/"
    if not LAN_HTTP
    else f"http://{LAN_IP or 'localhost'}:{APP_PORT}/accounts/google/callback/",
)
ADMIN_APPROVAL_EMAIL = get_env_var("ADMIN_APPROVAL_EMAIL", "")

# Google only accepts https:// or http://localhost redirect URIs, so Google
# sign-in cannot work over plain HTTP on the LAN. Hide it instead of sending
# users to a Google error page.
GOOGLE_LOGIN_ENABLED = bool(GOOGLE_OAUTH_CLIENT_ID) and (
    GOOGLE_OAUTH_REDIRECT_URI.startswith("https://")
    or "localhost" in GOOGLE_OAUTH_REDIRECT_URI
    or "127.0.0.1" in GOOGLE_OAUTH_REDIRECT_URI
)

# Email settings
EMAIL_BACKEND = get_env_var(
    "EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend"
)
EMAIL_HOST = get_env_var("EMAIL_HOST", "")
EMAIL_PORT = int(get_env_var("EMAIL_PORT", "587"))
EMAIL_USE_TLS = get_env_var("EMAIL_USE_TLS", "True") == "True"
EMAIL_HOST_USER = get_env_var("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = get_env_var("EMAIL_HOST_PASSWORD", "")
DEFAULT_FROM_EMAIL = get_env_var("DEFAULT_FROM_EMAIL", "webmaster@localhost")
SERVER_EMAIL = get_env_var("SERVER_EMAIL", "root@localhost")
ADMINS = (
    [("Admin", get_env_var("ADMIN_EMAIL", ""))]
    if get_env_var("ADMIN_EMAIL", "")
    else []
)

# Session settings
SESSION_COOKIE_AGE = 28800  # 8 hours
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_ENGINE = "django.contrib.sessions.backends.cached_db"

# Performance settings
DATA_UPLOAD_MAX_NUMBER_FIELDS = 5000
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# On PythonAnywhere you are usually limited to ONE worker process.
# LocMemCache is therefore fast (no network round-trip) and correct,
# because all requests share the same process memory.
CACHES = {
    "default": {
        "BACKEND": get_env_var(
            "CACHE_BACKEND", "django.core.cache.backends.locmem.LocMemCache"
        ),
        "LOCATION": get_env_var("CACHE_LOCATION", "syntexflow-cache"),
        "OPTIONS": {"MAX_ENTRIES": 10000},
    }
}

UNFOLD = {
    "SITE_TITLE": "SyntexFlow Admin",
    "SITE_HEADER": "SyntexFlow",
    "SITE_URL": "/",
    "SITE_ICON": None,
    "SITE_LOGO": None,
    "SITE_SYMBOL": "monitoring",
    "THEME": "dark",
    "SHOW_HISTORY": True,
    "SHOW_VIEW_ON_SITE": True,
    "SHOW_BACK_BUTTON": True,
    "COLORS": {
        "primary": {
            "50": "250 245 255",
            "100": "243 232 255",
            "200": "233 213 255",
            "300": "216 180 254",
            "400": "192 132 252",
            "500": "168 85 247",
            "600": "147 51 234",
            "700": "126 34 206",
            "800": "107 33 168",
            "900": "88 28 135",
        },
    },
    "ORDER": [
        "auth",
        "accounts",
        "core",
        "inventory",
        "purchases",
        "sales",
    ],
    "MODELS": {
        # Authentication
        "auth.Group": {
            "icon": "groups",
        },
        # Accounts
        "accounts.User": {
            "icon": "person",
        },
        "accounts.UserProfile": {
            "icon": "badge",
        },
        "accounts.UserActivityLog": {
            "icon": "history",
        },
        "accounts.LoginAttempt": {
            "icon": "lock_person",
        },
        # Core
        "core.Company": {
            "icon": "apartment",
        },
        "core.Branch": {
            "icon": "store",
        },
        "core.SystemSetting": {
            "icon": "settings",
        },
        "core.Notification": {
            "icon": "notifications_active",
        },
        "core.EmailTemplate": {
            "icon": "mail",
        },
        "core.Document": {
            "icon": "description",
        },
        "core.ActivityLog": {
            "icon": "receipt_long",
        },
        "core.PaymentMethod": {
            "icon": "payments",
        },
        # Inventory
        "inventory.Category": {
            "icon": "category",
        },
        "inventory.Product": {
            "icon": "inventory_2",
        },
        "inventory.StockMovement": {
            "icon": "swap_horiz",
        },
        "inventory.StockAlert": {
            "icon": "warning",
        },
        "inventory.InventoryAdjustment": {
            "icon": "tune",
        },
        # Purchases
        "purchases.PurchaseOrder": {
            "icon": "shopping_bag",
        },
        "purchases.PurchaseOrderItem": {
            "icon": "inventory",
        },
        # Sales
        "sales.Customer": {
            "icon": "person",
        },
        "sales.Sale": {
            "icon": "point_of_sale",
        },
        "sales.SaleItem": {
            "icon": "shopping_cart_checkout",
        },
        "sales.SaleReturn": {
            "icon": "assignment_return",
        },
        "sales.SaleReturnItem": {
            "icon": "undo",
        },
        "sales.Payment": {
            "icon": "credit_card",
        },
        "sales.CreditRecord": {
            "icon": "request_quote",
        },
    },
}

# Progressive web app settings
PWA_APP_NAME = "SyntexFlow"
PWA_APP_DESCRIPTION = "Syntex Flow Systems pharmacy management"
PWA_APP_THEME_COLOR = "#0E2F54"
PWA_APP_BACKGROUND_COLOR = "#FFF7E2"
PWA_APP_DISPLAY = "standalone"
PWA_APP_SCOPE = "/"
PWA_APP_ORIENTATION = "any"
PWA_APP_START_URL = "/"
PWA_APP_STATUS_BAR_COLOR = "default"
PWA_APP_ICONS = [
    {
        "src": "/static/pwa/icon-192.png",
        "sizes": "192x192",
        "type": "image/png",
        "purpose": "any maskable",
    },
    {
        "src": "/static/pwa/icon-512.png",
        "sizes": "512x512",
        "type": "image/png",
        "purpose": "any maskable",
    },
]
PWA_APP_ICONS_APPLE = [
    {
        "src": "/static/pwa/apple-touch-icon.png",
        "sizes": "180x180",
    },
]
PWA_APP_SPLASH_SCREEN = []
PWA_APP_DIR = "ltr"
PWA_APP_LANG = "en-US"
PWA_APP_SHORTCUTS = []
PWA_APP_SCREENSHOTS = []
PWA_APP_DEBUG_MODE = DEBUG
PWA_SERVICE_WORKER_PATH = str(BASE_DIR / "static" / "pwa" / "serviceworker.js")
