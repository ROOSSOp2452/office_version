from django.apps import AppConfig


class UserConfig(AppConfig):
    name = "user"

    def ready(self):
        from . import object_store
        from . import storage_checks
