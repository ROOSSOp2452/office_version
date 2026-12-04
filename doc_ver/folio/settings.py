import os
import sys
from pathlib import Path

if sys.platform == "win32":
    data_root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
else:
    data_root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
DATA = Path(os.environ.get("FOLIO_HOME") or data_root / "FolioHistory").resolve()
DATA.mkdir(parents=True, exist_ok=True)
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": DATA / "history.sqlite3",
                         "OPTIONS": {"timeout": 30}}}
INSTALLED_APPS = ["folio"]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
USE_I18N = False
LOGGING_CONFIG = None
SECRET_KEY = "offline-desktop"
