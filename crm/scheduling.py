import json
from datetime import timedelta, timezone

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.crypto import salted_hmac


def slot_version(slot):
    values = [
        str(slot.pk), str(slot.instructor_id), slot.starts_at.astimezone(timezone.utc).isoformat(),
        slot.duration_minutes, slot.service, slot.blocked,
    ]
    return salted_hmac("crm.slot_version", json.dumps(values), algorithm="sha256").hexdigest()


def validate_schedule(slots):
    minimum_break = timedelta(minutes=settings.CRM_BREAK_MINUTES)
    previous_slot = None
    previous_lesson = None
    consecutive_lessons = 0

    for slot in sorted(slots, key=lambda item: item.starts_at):
        if previous_slot and slot.starts_at < previous_slot.ends_at:
            raise ValidationError("Слот пересекается с другим слотом инструктора. Выберите другое время.")
        previous_slot = slot
        if slot.blocked:
            continue
        if previous_lesson and slot.starts_at - previous_lesson.ends_at >= minimum_break:
            consecutive_lessons = 0
        if consecutive_lessons == 2:
            raise ValidationError(
                f"После двух занятий нужен перерыв не менее {settings.CRM_BREAK_MINUTES} мин. Выберите другое время."
            )
        consecutive_lessons += 1
        previous_lesson = slot
