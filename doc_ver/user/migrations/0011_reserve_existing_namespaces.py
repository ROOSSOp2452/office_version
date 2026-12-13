from django.db import migrations


def reserve_existing(apps, schema_editor):
    Namespace = apps.get_model("user", "OwnerNamespace")
    for account in apps.get_model("user", "Account").objects.all().iterator():
        Namespace.objects.create(key=account.username.casefold(), account_id=account.pk)
    for org in apps.get_model("user", "Organization").objects.all().iterator():
        Namespace.objects.create(key=org.slug.casefold(), organization_id=org.pk)


class Migration(migrations.Migration):
    dependencies = [("user", "0010_owner_namespaces")]
    operations = [migrations.RunPython(reserve_existing, migrations.RunPython.noop)]
