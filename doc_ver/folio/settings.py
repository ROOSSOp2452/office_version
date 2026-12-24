import os
import sys
from pathlib import Path

if sys.platform == "win32":
    data_root = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
else:
    data_root = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
from folio.configuration import data_directory
DATA = data_directory(data_root).resolve()
DATA.mkdir(parents=True, exist_ok=True)
explicit_database = os.environ.get("FOLIO_DATABASE_PATH")
test_database = os.environ.get("FOLIO_TEST_DATABASE")
if explicit_database:
    database_name = Path(explicit_database).resolve()
elif os.environ.get("DOCVER_HOME") or os.environ.get("FOLIO_HOME"):
    database_name = DATA / "history.sqlite3"
elif test_database:
    database_name = Path(test_database).resolve()
else:
    database_name = DATA / "history.sqlite3"
database_name.parent.mkdir(parents=True, exist_ok=True)
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": database_name,
                         "OPTIONS": {"timeout": 30}}}
INSTALLED_APPS = ["folio"]
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
USE_I18N = False
LOGGING_CONFIG = None
SECRET_KEY = "offline-desktop"
