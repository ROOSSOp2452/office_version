import uuid
from django.db import migrations, models


def populate(apps, schema_editor):
    Repo = apps.get_model('user', 'ManagedRepository')
    for pk in Repo.objects.using(schema_editor.connection.alias).values_list('pk', flat=True).iterator():
        Repo.objects.using(schema_editor.connection.alias).filter(pk=pk).update(clone_identity=uuid.uuid4())


class Migration(migrations.Migration):
    dependencies = [('user', '0011_reserve_existing_namespaces'), ('folio', '0008_repository_remote_identity')]
    operations = [
        migrations.AddField(model_name='managedrepository', name='clone_identity', field=models.UUIDField(null=True, editable=False)),
        migrations.RunPython(populate, migrations.RunPython.noop),
        migrations.AlterField(model_name='managedrepository', name='clone_identity', field=models.UUIDField(default=uuid.uuid4, unique=True, editable=False)),
    ]
