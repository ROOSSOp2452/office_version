# Only the in-process ORM and its SQLite backend are used by Doc-Ver.
from PyInstaller.utils.hooks import collect_submodules

hiddenimports = collect_submodules("django.db.backends.sqlite3") + [
    "django.core.management.commands.migrate", "django.db.models.sql.compiler",
    "django.core.cache.backends.locmem", "django.db.migrations.serializer",
    "django.template.backends.django", "django.core.management.commands.sqlflush",
]
