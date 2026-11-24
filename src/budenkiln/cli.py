"""Installed application entry points, independent of the source checkout."""
import os
import sys


def manage():
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "budenkiln.config.settings.development")
    from django.core.management import execute_from_command_line
    execute_from_command_line(["budenkiln-manage", *sys.argv[1:]])
