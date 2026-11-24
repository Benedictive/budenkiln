from django.apps import AppConfig


class BudenkilnConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "budenkiln.web"
    # Keep existing migration identities and budenkiln_* database tables.
    label = "budenkiln"
