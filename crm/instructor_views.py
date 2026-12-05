from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from .auth import administrator_required, instructor_required
from .bookings import record_change
from .forms import SlotForm
from .instructor_forms import InstructorRequestForm, InstructorRequestReviewForm
from .models import Booking, BookingChange, InstructorRequest, Slot
from .slot_editing import save_slot_form, slot_initial


def current_instructor(request):
    instructor = getattr(request.user, "instructor_profile", None)
    if instructor is None:
        raise PermissionDenied
    return instructor


@never_cache
@instructor_required
@require_GET
def instructor_requests(request):
    instructor = current_instructor(request)
    requests = InstructorRequest.objects.filter(instructor=instructor).order_by("-created_at", "-pk")
    return render(request, "crm/instructor_requests.html", {"instructor_requests": requests})


@never_cache
@instructor_required
@require_http_methods(["GET", "POST"])
def new_instructor_request(request, slot_id):
    instructor = current_instructor(request)
    slots = Slot.objects.filter(instructor=instructor).select_related("instructor")
    slot = get_object_or_404(slots, pk=slot_id)
    if slot.blocked:
        messages.error(request, "Этот слот уже закрыт для записи.")
        return redirect("my_schedule")

    form = InstructorRequestForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        with transaction.atomic():
            slot = get_object_or_404(slots, pk=slot_id)
            if slot.blocked or not constant_time_compare(request.POST.get("slot_version", ""), slot.version):
                messages.error(request, "Слот изменился. Проверьте расписание перед отправкой запроса.")
                return redirect("my_schedule")
            _, created = InstructorRequest.objects.get_or_create(
                instructor=instructor, slot=slot, starts_at=slot.starts_at, duration_minutes=slot.duration_minutes,
                kind=form.cleaned_data["kind"], status=InstructorRequest.Status.PENDING,
                defaults={"note": form.cleaned_data["note"]},
            )
        if created:
            messages.success(request, "Запрос отправлен администратору.")
        else:
            messages.info(request, "Такой запрос уже ожидает рассмотрения.")
        return redirect("instructor_requests")

    return render(request, "crm/instructor_request_form.html", {"form": form, "slot": slot})


@never_cache
@administrator_required
@require_GET
def admin_instructor_requests(request):
    requests = (
        InstructorRequest.objects.select_related("instructor")
        .order_by("reviewed_at", "-created_at", "-pk")
    )
    return render(request, "crm/instructor_requests.html", {"instructor_requests": requests, "review_queue": True})


def close_requested_slot(item, actor, now):
    slot = item.slot
    confirmed = slot.bookings.filter(status=Booking.Status.CONFIRMED).first()
    if confirmed:
        if not confirmed.can_change:
            raise ValidationError("Занятие уже проведено. Закрыть слот по запросу нельзя.")
        record_change(
            confirmed, actor, BookingChange.Action.CANCEL,
            {
                "initiator": BookingChange.Initiator.PARK,
                "reason": "Инструктор не сможет провести занятие.",
            },
            now,
        )
    slot.bookings.filter(status=Booking.Status.HOLD).delete()
    slot.blocked = True
    slot.save(update_fields=["blocked"])


def change_review_status(item, actor, action, response):
    if action == "reopen":
        if item.status == InstructorRequest.Status.PENDING:
            return "Запрос уже ожидает рассмотрения."
        if item.status != InstructorRequest.Status.RESOLVED:
            raise ValidationError("Этот запрос завершён закрытием слота.")
        duplicate = InstructorRequest.objects.filter(
            instructor=item.instructor, slot=item.slot, starts_at=item.starts_at,
            duration_minutes=item.duration_minutes, kind=item.kind, status=InstructorRequest.Status.PENDING,
        ).exists()
        if duplicate:
            raise ValidationError("По этому слоту уже есть необработанный запрос того же типа.")
        item.status = InstructorRequest.Status.PENDING
        item.reviewed_by = None
        item.reviewed_at = None
        item.save(update_fields=["status", "reviewed_by", "reviewed_at"])
        return "Запрос отмечен необработанным."

    if action not in {"resolve", "close"}:
        raise ValidationError("Выберите действие для запроса.")
    if item.status != InstructorRequest.Status.PENDING:
        return "Запрос уже обработан."

    now = timezone.now()
    if action == "close":
        if item.kind != InstructorRequest.Kind.ABSENCE or not item.matches_slot:
            raise ValidationError("Слот можно закрыть по запросу об отсутствии для исходного времени и инструктора.")
        close_requested_slot(item, actor, now)
    item.status = InstructorRequest.Status.CLOSED if action == "close" else InstructorRequest.Status.RESOLVED
    item.response = response
    item.reviewed_by = actor
    item.reviewed_at = now
    item.save(update_fields=["status", "response", "reviewed_by", "reviewed_at"])
    return "Слот закрыт. Расписание и бронирование обновлены." if action == "close" else "Запрос обработан."


@never_cache
@administrator_required
@require_http_methods(["GET", "POST"])
def admin_review_instructor_request(request, request_id):
    queue = InstructorRequest.objects.select_related("instructor", "slot__instructor")
    item = get_object_or_404(queue, pk=request_id)
    action = request.POST.get("action")
    review_form = InstructorRequestReviewForm(
        request.POST if action in {"resolve", "close"} else None, initial={"response": item.response},
    )
    slot_form = None
    open_editor = action == "save_slot"
    if request.method == "POST":
        try:
            with transaction.atomic():
                item = get_object_or_404(queue, pk=request_id)
                if action == "save_slot":
                    if item.status != InstructorRequest.Status.PENDING or not item.matches_slot:
                        raise ValidationError("Запрос или исходный слот изменился. Проверьте текущие данные.")
                    slot_form = SlotForm(request.POST)
                    if save_slot_form(slot_form, item.slot):
                        messages.success(request, "Изменения слота сохранены.")
                        slot_form = None
                        open_editor = False
                elif action not in {"resolve", "close"} or review_form.is_valid():
                    note = review_form.cleaned_data["response"] if review_form.is_bound else ""
                    result = change_review_status(item, request.user, action, note)
                    messages.success(request, result)
                    if action == "close":
                        return redirect("admin_review_instructor_request", request_id=item.pk)
        except ValidationError as error:
            messages.error(request, error.messages[0])
            slot_form = None
        item = get_object_or_404(queue, pk=request_id)

    pending = item.status == InstructorRequest.Status.PENDING
    matches_slot = item.matches_slot
    allocation = item.slot.allocation if pending and matches_slot else None
    booking = allocation if allocation and allocation.status == Booking.Status.CONFIRMED else None
    can_edit = pending and matches_slot and allocation is None
    if can_edit and slot_form is None:
        slot_form = SlotForm(initial=slot_initial(item.slot))
    return render(request, "crm/admin_instructor_request.html", {
        "item": item, "form": review_form, "pending": pending, "matches_slot": matches_slot,
        "can_close": pending and matches_slot and item.kind == InstructorRequest.Kind.ABSENCE
                     and (not booking or booking.can_change),
        "can_edit": can_edit, "slot_form": slot_form, "open_editor": open_editor, "booking": booking,
        "is_held": allocation and allocation.status == Booking.Status.HOLD,
    })
