from django.db import migrations, models
from folio.migration_operations import AddFieldIfMissing


def invalidate_diffs(apps, schema_editor):
    apps.get_model('folio', 'TrackedFile').objects.exclude(status='Unmodified').update(current_hash='')


class Migration(migrations.Migration):
    dependencies = [("folio", "0005_stash")]
    operations = [
        AddFieldIfMissing("commit", "author_name", models.CharField(max_length=200, blank=True)),
        AddFieldIfMissing("commit", "author_email", models.EmailField(max_length=254, blank=True)),
        migrations.RunPython(invalidate_diffs, migrations.RunPython.noop),
    ]
