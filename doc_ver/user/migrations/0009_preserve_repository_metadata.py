from django.db import migrations
from django.db.models import F


def preserve_existing(apps, schema_editor):
    repositories = apps.get_model("user", "ManagedRepository")
    repositories.objects.filter(public=True).update(visibility="public")
    repositories.objects.filter(created_by__isnull=True).update(created_by_id=F("owner_id"))


class Migration(migrations.Migration):
    dependencies = [("user", "0008_organizationinvitation_organizationmembership_and_more")]
    operations = [migrations.RunPython(preserve_existing, migrations.RunPython.noop)]
