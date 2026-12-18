"""A machine is one row per switch port and serial number (fpgas.online-infra#196): `serial` alone is no longer unique.

Every row of before has verified_port "" and stays what it was. Only fleet_machine is written again (SQLite has no
other way to change a column), not the events or the gateway's records; docs/verify-events.md has the times.

Backwards, a serial number with a row on more than one port cannot be kept, and which of its rows is the Pi is not for a
migration to say: it stops before it has changed anything.
"""

from django.db import migrations, models
from django.db.models import Count


def refuse_two_rows_of_a_serial(apps, schema_editor):
    Machine = apps.get_model("fleet", "Machine")
    twice = Machine.objects.order_by().values("serial").annotate(rows=Count("id")).filter(rows__gt=1)
    serials = list(twice.order_by("serial").values_list("serial", flat=True))
    if not serials:
        return
    rows = Machine.objects.filter(serial__in=serials[:10]).order_by("serial", "verified_port")
    listed = "\n".join(f"  id {m.pk}: serial {m.serial!r}, port {m.verified_port or 'none'}, last seen {m.last_seen}"
                       for m in rows)
    raise RuntimeError(
        f"{len(serials)} serial number(s) have a row on more than one switch port, and the older schema takes one row "
        f"each. Nothing was changed. Stop the fleet consumer, delete the rows that are not to be kept (with their "
        f"events: Machine.objects.filter(pk=ID).delete() in manage.py shell), and migrate again. The rows"
        f"{' of the first 10' if len(serials) > 10 else ''}:\n{listed}")


class Migration(migrations.Migration):

    dependencies = [
        ("fleet", "0009_machine_last_start"),
    ]

    operations = [
        migrations.AddField(
            model_name="machine",
            name="verified_port",
            field=models.CharField(blank=True, db_default="", default="", max_length=64),
        ),
        migrations.AlterField(
            model_name="machine",
            name="serial",
            field=models.CharField(max_length=32),
        ),
        migrations.AddConstraint(
            model_name="machine",
            constraint=models.UniqueConstraint(fields=("serial", "verified_port"), name="uniq_machine_serial_port"),
        ),
        # last, so that going backwards it comes first
        migrations.RunPython(migrations.RunPython.noop, refuse_two_rows_of_a_serial),
    ]
