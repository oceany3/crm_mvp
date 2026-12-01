from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [("crm", "0004_snapshot_existing_bookings")]

    operations = [
        migrations.CreateModel(
            name="ClientCardChange",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("changes", models.JSONField()),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
                ("client", models.ForeignKey(
                    on_delete=django.db.models.deletion.PROTECT, related_name="card_changes", to="crm.client",
                )),
            ],
            options={"ordering": ["-created_at", "-pk"]},
        ),
    ]
