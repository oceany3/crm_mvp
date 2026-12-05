from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError

from .models import Booking, BookingChange, Slot


def create_booking(slot, client, actor, now, *, hold=False):
    # The caller has checked availability inside the same write transaction.
    slot.bookings.filter(status=Booking.Status.HOLD, expires_at__lte=now).delete()
    return Booking.objects.create(
        slot=slot, client=client, created_by=actor,
        status=Booking.Status.HOLD if hold else Booking.Status.CONFIRMED,
        expires_at=min(slot.starts_at, now + timedelta(minutes=settings.CRM_HOLD_MINUTES)) if hold else None,
    )


def record_change(booking, actor, action, data, now, *, replacement=None):
    if booking.completed_at is not None:
        raise ValidationError("Занятие уже проведено.")
    initiator = ""
    late_cancellation = False
    if action == BookingChange.Action.CANCEL:
        booking.status = Booking.Status.CANCELLED
        initiator = data.get("initiator", BookingChange.Initiator.CLIENT)
        notice = settings.CRM_CANCEL_NOTICE_MINUTES
        late_cancellation = bool(
            notice and initiator == BookingChange.Initiator.CLIENT
            and now > booking.starts_at - timedelta(minutes=notice)
        )
        if initiator == BookingChange.Initiator.PARK and data.get("close_slot"):
            Slot.objects.filter(pk=booking.slot_id).update(blocked=True)
    elif action == BookingChange.Action.MOVE:
        booking.status = Booking.Status.MOVED
    else:
        booking.attendance = action
    booking.save(update_fields=["status", "attendance"])
    BookingChange.objects.create(
        booking=booking, actor=actor, action=action,
        initiator=initiator, late_cancellation=late_cancellation, replacement=replacement,
        reason=data.get("reason", ""), comment=data.get("comment", ""),
    )
