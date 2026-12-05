from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from .auth import administrator_required, client_required, current_client
from .bookings import create_booking, record_change
from .forms import BookingChangeForm
from .models import Account, Booking, BookingChange, Slot
from .scheduling import validate_schedule
from .views import SLOT_CHANGED, SLOT_UNAVAILABLE, render_schedule, selected_slot


@never_cache
@client_required
@require_GET
def portal(request):
    client = current_client(request)
    now = timezone.now()
    bookings = client.bookings.exclude(status=Booking.Status.HOLD).order_by("-created_at", "-pk")
    upcoming = (
        booking for booking in bookings
        if booking.status == Booking.Status.CONFIRMED
        and booking.attendance != Booking.Attendance.NO_SHOW
        and booking.starts_at >= now
    )
    next_lesson = min(upcoming, key=lambda booking: booking.starts_at, default=None)
    holds = client.bookings.active_at(now).filter(status=Booking.Status.HOLD).order_by("expires_at")
    return render(request, "crm/portal.html", {
        "bookings": bookings, "holds": holds, "next_lesson": next_lesson,
    })


@never_cache
@client_required
@require_GET
def client_profile(request):
    return render(request, "crm/client_profile.html", {"client": current_client(request)})


@never_cache
@client_required
@require_POST
def reserve(request, slot_id):
    client = current_client(request)
    with transaction.atomic():
        now = timezone.now()
        slot = selected_slot(slot_id, now)
        allocation = slot.allocation
        if slot.availability == Slot.Availability.HELD and allocation.client_id == client.pk:
            return redirect("confirm_hold", booking_id=allocation.pk)
        if slot.availability != Slot.Availability.AVAILABLE:
            messages.error(request, SLOT_UNAVAILABLE)
        elif not constant_time_compare(request.POST.get("slot_version", ""), slot.version):
            messages.error(request, SLOT_CHANGED)
        else:
            hold = create_booking(slot, client, request.user, now, hold=True)
            return redirect("confirm_hold", booking_id=hold.pk)
    return redirect("portal_calendar")


@never_cache
@client_required
@require_http_methods(["GET", "POST"])
def confirm_hold(request, booking_id):
    bookings = current_client(request).bookings
    if request.method == "POST":
        with transaction.atomic():
            now = timezone.now()
            booking = bookings.active_at(now).filter(pk=booking_id).first()
            if booking and booking.status == Booking.Status.CONFIRMED:
                return redirect("booking_detail", booking_id=booking.pk)
            if booking:
                booking.status = Booking.Status.CONFIRMED
                booking.expires_at = None
                booking.created_at = now
                booking.save(update_fields=["status", "expires_at", "created_at"])
        if booking:
            messages.success(request, "Запись на занятие подтверждена.")
            return redirect("booking_detail", booking_id=booking.pk)
    else:
        booking = bookings.active_at(timezone.now()).filter(pk=booking_id).first()
        if booking and booking.status == Booking.Status.CONFIRMED:
            return redirect("booking_detail", booking_id=booking.pk)
        if booking:
            return render(request, "crm/hold.html", {"booking": booking})

    messages.error(request, "Резерв больше не действует. Выберите свободный слот заново.")
    return redirect("portal_calendar")


def visible_booking(request, booking_id):
    bookings = Booking.objects.exclude(status=Booking.Status.HOLD).select_related("client")
    if request.user.role == Account.Role.CLIENT:
        bookings = bookings.filter(client=current_client(request))
    elif request.user.role != Account.Role.ADMIN:
        raise PermissionDenied
    return get_object_or_404(bookings, pk=booking_id)


@never_cache
@login_required
@require_GET
def booking_detail(request, booking_id):
    booking = visible_booking(request, booking_id)
    return render(request, "crm/booking_detail.html", {
        "booking": booking,
        "changes": booking.changes.order_by("-created_at", "-pk"),
        "can_change": booking.can_change,
        "can_complete": booking.can_complete_at(timezone.now()) and request.user.role == Account.Role.ADMIN,
    })


@never_cache
@administrator_required
@require_POST
def complete_booking(request, booking_id):
    with transaction.atomic():
        booking = get_object_or_404(Booking, pk=booking_id)
        now = timezone.now()
        if booking.completed_at:
            messages.info(request, "Проведение уже отмечено.")
        elif booking.can_complete_at(now):
            booking.completed_at = now
            booking.save(update_fields=["completed_at"])
            BookingChange.objects.create(booking=booking, actor=request.user, action=BookingChange.Action.COMPLETE)
            messages.success(request, "Проведение занятия отмечено.")
        else:
            messages.error(request, "Проведение можно отметить после окончания подтверждённого занятия без отметки о неявке.")
    return redirect("booking_detail", booking_id=booking_id)


@never_cache
@login_required
@require_GET
def transfer_calendar(request, booking_id):
    booking = visible_booking(request, booking_id)
    if not booking.can_change:
        messages.error(request, "Перенести можно подтверждённую бронь.")
        return redirect("booking_detail", booking_id=booking.pk)
    return render_schedule(request, client=booking.client, transfer=booking)


ACTION_TITLES = {
    BookingChange.Action.CANCEL: "Отменить занятие",
    BookingChange.Action.MOVE: "Подтвердить перенос",
    BookingChange.Action.NO_SHOW: "Отметить неявку",
    BookingChange.Action.LATE: "Отметить опоздание",
}
ACTION_MESSAGES = {
    BookingChange.Action.CANCEL: "Занятие отменено.",
    BookingChange.Action.MOVE: "Занятие перенесено.",
    BookingChange.Action.NO_SHOW: "Неявка отмечена.",
    BookingChange.Action.LATE: "Опоздание отмечено.",
}


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def change_booking(request, booking_id, action, slot_id=None):
    booking = visible_booking(request, booking_id)
    transferring = action == BookingChange.Action.MOVE
    if action not in ACTION_TITLES or transferring != (slot_id is not None):
        raise Http404
    admin = request.user.role == Account.Role.ADMIN
    if not admin and action in (BookingChange.Action.LATE, BookingChange.Action.NO_SHOW):
        raise PermissionDenied
    if not booking.can_change:
        messages.error(request, "Изменить можно подтверждённую бронь.")
        return redirect("booking_detail", booking_id=booking.pk)

    target = selected_slot(slot_id) if transferring else None
    form = BookingChangeForm(
        request.POST if request.method == "POST" else None,
        initial={"slot_version": target.version} if target else {},
        admin_cancellation=admin and action == BookingChange.Action.CANCEL, transfer=transferring,
    )
    if form.is_valid():
        try:
            with transaction.atomic():
                now = timezone.now()
                booking = visible_booking(request, booking_id)
                if not booking.can_change:
                    raise ValidationError("Бронь уже изменена. Откройте её заново.")
                replacement = None
                if transferring:
                    target = selected_slot(slot_id, now)
                    if target.pk == booking.slot_id or target.availability != Slot.Availability.AVAILABLE:
                        raise ValidationError(SLOT_UNAVAILABLE)
                    if not constant_time_compare(form.cleaned_data["slot_version"], target.version):
                        raise ValidationError(SLOT_CHANGED)
                    validate_schedule(Slot.objects.filter(instructor_id=target.instructor_id))
                    replacement = create_booking(target, booking.client, request.user, now)
                record_change(booking, request.user, action, form.cleaned_data, now, replacement=replacement)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(
                request, "Занятие отменено. Слот закрыт для записи."
                if action == BookingChange.Action.CANCEL and form.cleaned_data.get("close_slot")
                else ACTION_MESSAGES[action],
                extra_tags="is-cancelled" if action == BookingChange.Action.CANCEL else "",
            )
            return redirect("booking_detail", booking_id=replacement.pk if replacement else booking.pk)
    elif request.method == "GET" and target and (
        target.pk == booking.slot_id or target.availability != Slot.Availability.AVAILABLE
    ):
        messages.error(request, SLOT_UNAVAILABLE)
        return redirect("transfer_calendar", booking_id=booking.pk)

    return render(request, "crm/booking_change.html", {
        "booking": booking, "form": form, "operation": ACTION_TITLES[action],
        "target": target,
    })
