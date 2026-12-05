from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from .models import Booking, Slot
from .scheduling import validate_schedule


def slot_initial(slot):
    start = timezone.localtime(slot.starts_at)
    return {
        "instructor": slot.instructor_id, "day": start.date(), "start_time": start.time(),
        "duration_minutes": slot.duration_minutes, "service": slot.service, "blocked": slot.blocked,
        "slot_version": slot.version,
    }


def require_editable_slot(slot):
    allocation = slot.allocation
    if allocation:
        if allocation.status == Booking.Status.HOLD:
            raise ValidationError("Слот в резерве и пока недоступен для изменения.")
        raise ValidationError("Занятый слот нельзя изменить.")


def save_slot_form(form, slot):
    """Validate against the state loaded in the caller's write transaction."""
    editing = not slot._state.adding
    if editing:
        require_editable_slot(slot)
    if not form.is_valid():
        return False
    data = form.cleaned_data
    if editing and not constant_time_compare(data["slot_version"], slot.version):
        raise ValidationError("Слот уже изменён. Откройте его заново и проверьте данные.")

    time_changed = editing and slot.starts_at != data["starts_at"]
    for field in ("instructor", "starts_at", "duration_minutes", "service", "blocked"):
        setattr(slot, field, data[field])
    other_slots = Slot.objects.filter(instructor=slot.instructor).exclude(pk=slot.pk)
    try:
        validate_schedule([*other_slots, slot])
    except ValidationError as error:
        form.add_error("start_time", error)
        return False
    if time_changed:
        # Older holds could expire after the original start. Moving this slot must not revive them.
        slot.bookings.filter(status=Booking.Status.HOLD).delete()
    slot.save()
    return True
