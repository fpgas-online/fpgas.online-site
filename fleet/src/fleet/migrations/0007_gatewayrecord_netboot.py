from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("fleet", "0006_bootevent_machine_stage_index"),
    ]

    operations = [
        migrations.AlterField(
            model_name="gatewayrecord",
            name="kind",
            field=models.CharField(choices=[("port", "port"), ("lease", "lease"), ("netboot", "netboot")], max_length=8),
        ),
    ]
