"""Production settings; secrets and writable state are outside the release."""
import os
from .settings import *  # noqa: F403

DEBUG = False
SECRET_KEY = os.environ["BUDENKILN_SECRET_KEY"]
ALLOWED_HOSTS = os.environ["BUDENKILN_ALLOWED_HOSTS"].split(",")
DATABASES = {"default": {
    "ENGINE": "django.db.backends.sqlite3",
    "NAME": os.environ.get("BUDENKILN_DATABASE", "/var/lib/budenkiln/db.sqlite3"),
    "OPTIONS": {"timeout": 5},
}}
STATIC_URL = "/static/"
STATIC_ROOT = os.environ["BUDENKILN_STATIC_ROOT"]
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"},
}
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = False  # The existing client reads the CSRF cookie.
# Local HTTP remains an explicit deployment choice until TLS/login are designed.
SECURE_SSL_REDIRECT = False
