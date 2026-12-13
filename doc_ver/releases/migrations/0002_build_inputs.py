from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("releases", "0001_initial")]
    operations = [
        migrations.AddField("buildjob", "builder_image", models.CharField(max_length=255, blank=True)),
        migrations.AddField("buildjob", "server_url", models.URLField(blank=True)),
    ]
