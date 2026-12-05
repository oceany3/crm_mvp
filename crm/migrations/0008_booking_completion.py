import django.db.models.deletion
import uuid
from django.db import migrations, models


def add_snapshot_instructor_ids(apps, schema_editor):
    using = schema_editor.connection.alias
    Instructor = apps.get_model("crm", "Instructor")
    Booking = apps.get_model("crm", "Booking")
    ids_by_name = {}
    for pk, name in Instructor.objects.using(using).values_list("pk", "full_name"):
        ids_by_name.setdefault(name, []).append(pk)
    for booking in Booking.objects.using(using).select_related("slot__instructor").iterator(chunk_size=500):
        snapshot = booking.slot_snapshot
        if snapshot.get("instructor_id"):
            continue
        name = snapshot.get("instructor")
        # A confirmed booking prevents reassigning its slot, including after a rename.
        if booking.status == "confirmed" or name == booking.slot.instructor.full_name:
            instructor_id = booking.slot.instructor_id
        elif len(ids_by_name.get(name, [])) == 1:
            instructor_id = ids_by_name[name][0]
        else:
            continue
        snapshot["instructor_id"] = str(instructor_id)
        booking.save(using=using, update_fields=["slot_snapshot"])


class Migration(migrations.Migration):
    dependencies = [("crm", "0007_slot_services")]
    operations = [
        migrations.AddField(
            model_name="booking", name="completed_at", field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AlterField(
            model_name="bookingchange", name="action",
            field=models.CharField(max_length=12, choices=[
                ("cancel", "Отмена"), ("move", "Перенос"), ("no_show", "Неявка"),
                ("late", "Опоздание"), ("complete", "Занятие проведено"),
            ]),
        ),
        migrations.CreateModel(
            name="RentalDay",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("day", models.DateField(db_index=True, verbose_name="Дата")),
                ("equipment", models.CharField(max_length=12, verbose_name="Вид снаряжения", choices=[
                    ("skis", "Горные лыжи"), ("snowboard", "Сноуборд"), ("tube", "Тюбинг"),
                ])),
                ("capacity", models.PositiveIntegerField(verbose_name="Лимит выдач за день")),
                ("issued", models.PositiveIntegerField(default=0, verbose_name="Фактически выдано")),
                ("instructor", models.ForeignKey(to="crm.instructor", null=True, blank=True,
                                                 on_delete=django.db.models.deletion.PROTECT, verbose_name="Инструктор")),
            ],
            options={"constraints": [
                models.UniqueConstraint(fields=("day", "instructor", "equipment"), name="one_daily_rental_allocation"),
                models.UniqueConstraint(fields=("day", "equipment"), condition=models.Q(instructor__isnull=True), name="one_daily_unassigned_rental"),
                models.CheckConstraint(condition=models.Q(issued__lte=models.F("capacity")), name="issued_within_rental_capacity"),
            ]},
        ),
        migrations.RunPython(add_snapshot_instructor_ids, migrations.RunPython.noop),
    ]
