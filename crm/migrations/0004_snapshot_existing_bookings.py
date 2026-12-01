from django.db import migrations


def snapshot_existing_bookings(apps, schema_editor):
    Booking = apps.get_model("crm", "Booking")
    bookings = Booking.objects.using(schema_editor.connection.alias)
    pending = []
    for booking in bookings.select_related("slot__instructor").iterator(chunk_size=500):
        slot = booking.slot
        booking.slot_snapshot = {
            "starts_at": slot.starts_at.isoformat(), "duration_minutes": slot.duration_minutes,
            "service": slot.service, "instructor": slot.instructor.full_name,
        }
        pending.append(booking)
        if len(pending) == 500:
            bookings.bulk_update(pending, ["slot_snapshot"])
            pending.clear()
    if pending:
        bookings.bulk_update(pending, ["slot_snapshot"])


class Migration(migrations.Migration):
    dependencies = [("crm", "0003_bookingchange_booking_attendance_booking_expires_at_and_more")]
    operations = [migrations.RunPython(snapshot_existing_bookings, migrations.RunPython.noop)]
