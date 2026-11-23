import os
from pathlib import Path

DATA = Path(os.environ.get("FOLIO_HOME") or Path(os.environ["LOCALAPPDATA"]) / "FolioHistory").resolve()
DATA.mkdir(parents=True, exist_ok=True)
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": DATA / "history.sqlite3",
                         "OPTIONS": {"timeout": 30}}}
INSTALLED_APPS = ["folio"]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
USE_I18N = False
LOGGING_CONFIG = None
SECRET_KEY = "offline-desktop"
