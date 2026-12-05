from django.db import migrations, models


def rename_generic_slots(apps, schema_editor):
    slots = apps.get_model("crm", "Slot").objects.using(schema_editor.connection.alias)
    slots.filter(service="Индивидуальное занятие").update(service="Занятие по горным лыжам или сноуборду")


class Migration(migrations.Migration):
    dependencies = [("crm", "0006_instructor_request")]

    operations = [
        migrations.AlterField(
            model_name="slot",
            name="service",
            field=models.CharField(max_length=150, choices=[
                ("Занятие по горным лыжам", "Занятие по горным лыжам"),
                ("Занятие по сноуборду", "Занятие по сноуборду"),
                ("Занятие по горным лыжам или сноуборду", "Занятие по горным лыжам или сноуборду"),
            ]),
        ),
        migrations.RunPython(rename_generic_slots, migrations.RunPython.noop),
    ]
