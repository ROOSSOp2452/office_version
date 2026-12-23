import uuid

from django.db import migrations, models


def populate_clone_identity(apps, schema_editor):
    ManagedRepository = apps.get_model(
        "user", "ManagedRepository"
    )

    db_alias = schema_editor.connection.alias

    repositories = ManagedRepository.objects.using(
        db_alias
    ).filter(clone_identity__isnull=True)

    for repository in repositories.iterator():
        repository.clone_identity = uuid.uuid4()
        repository.save(
            using=db_alias,
            update_fields=["clone_identity"],
        )


class Migration(migrations.Migration):

    dependencies = [
        ("user", "0011_reserve_existing_namespaces"),
    ]

    operations = [
        migrations.AddField(
            model_name="managedrepository",
            name="clone_identity",
            field=models.UUIDField(
                null=True,
                editable=False,
            ),
        ),
        migrations.RunPython(
            populate_clone_identity,
            migrations.RunPython.noop,
        ),
        migrations.AlterField(
            model_name="managedrepository",
            name="clone_identity",
            field=models.UUIDField(
                default=uuid.uuid4,
                editable=False,
                unique=True,
            ),
        ),
    ]
