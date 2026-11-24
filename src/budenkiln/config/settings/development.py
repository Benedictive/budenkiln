"""Mock-friendly local settings; writable state stays outside the source tree."""
import os
from pathlib import Path
from .base import *  # noqa: F403

DEBUG = True
SECRET_KEY = "development-only-budenkiln-key-do-not-use-in-production"
ALLOWED_HOSTS = ["*"]
# Preserve existing local data when upgrading an older checkout.
legacy = Path.cwd() / "kiln" / "db.sqlite3"
default_database = legacy if legacy.is_file() else Path.cwd() / "db.sqlite3"
DATABASES = {"default": {
    "ENGINE": "django.db.backends.sqlite3",
    "NAME": os.environ.get("BUDENKILN_DATABASE", default_database),
}}
