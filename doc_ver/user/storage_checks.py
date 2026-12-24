from django.conf import settings
from django.core.checks import Error, register
from django.core.files.storage import storages


@register()
def check_primary_storage(app_configs, **kwargs):
    if not getattr(settings, "OBJECT_STORAGE_PRIMARY", False):
        return []
    try:
        storages[settings.GRAPH_STORAGE_ALIAS]
    except Exception:
        return [Error("Primary storage configuration is incomplete or invalid.",
                      hint="Set B2_BUCKET_NAME, B2_ENDPOINT_URL, B2_APPLICATION_KEY_ID and B2_APPLICATION_KEY in the private server environment.",
                      id="user.E001")]
    return []
