from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("crm", "0005_client_card_change")]

    operations = [
        migrations.CreateModel(
            name="InstructorRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("starts_at", models.DateTimeField()),
                ("duration_minutes", models.PositiveSmallIntegerField()),
                ("kind", models.CharField(
                    max_length=12,
                    choices=[("adjustment", "Изменение расписания"), ("absence", "Не смогу провести занятие")],
                )),
                ("note", models.TextField(blank=True, max_length=500)),
                ("status", models.CharField(
                    max_length=12, default="pending",
                    choices=[("pending", "Ожидает рассмотрения"), ("resolved", "Обработан"), ("closed", "Слот закрыт")],
                )),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("response", models.TextField(blank=True, max_length=500)),
                ("reviewed_at", models.DateTimeField(blank=True, null=True)),
                ("instructor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="crm.instructor")),
                ("reviewed_by", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL,
                    blank=True, null=True, related_name="+",
                )),
                ("slot", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="crm.slot")),
            ],
            options={"constraints": [
                models.UniqueConstraint(
                    fields=("instructor", "slot", "starts_at", "duration_minutes", "kind"),
                    condition=models.Q(status="pending"), name="one_pending_instructor_request",
                ),
            ]},
        ),
    ]
