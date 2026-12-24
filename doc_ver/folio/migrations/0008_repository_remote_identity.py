from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('folio', '0007_merge_author_history')]
    operations = [
        migrations.AddField(model_name='repository', name='remote_identity', field=models.JSONField(default=dict, blank=True)),
        migrations.AlterField(model_name='repository', name='remote_url', field=models.URLField(blank=True, max_length=2048)),
    ]
