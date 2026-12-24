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
        # 0012_repository_clone_identity contains the same clone_identity
        # migration and is the canonical path used by later migrations.
        ("user", "0012_repository_clone_identity"),
    ]

    operations = []
