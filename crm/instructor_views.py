from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from .auth import administrator_required, instructor_required
from .bookings import record_change
from .instructor_forms import InstructorRequestForm, InstructorRequestReviewForm
from .models import Booking, BookingChange, InstructorRequest, Slot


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


@never_cache
@administrator_required
@require_http_methods(["GET", "POST"])
def admin_review_instructor_request(request, request_id):
    queue = InstructorRequest.objects.select_related("slot", "instructor")
    item = get_object_or_404(queue, pk=request_id)
    form = InstructorRequestReviewForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        action = request.POST.get("action")
        with transaction.atomic():
            item = get_object_or_404(queue, pk=request_id)
            if item.status != InstructorRequest.Status.PENDING:
                messages.info(request, "Запрос уже обработан.")
                return redirect("admin_review_instructor_request", request_id=item.pk)

            if action not in {"resolve", "close"}:
                form.add_error(None, "Выберите действие для запроса.")
            elif action == "close" and (item.kind != InstructorRequest.Kind.ABSENCE or not item.matches_slot):
                form.add_error(None, "Слот можно закрыть по запросу об отсутствии для исходного времени и инструктора.")
            else:
                now = timezone.now()
                if action == "close":
                    close_requested_slot(item, request.user, now)
                item.status = InstructorRequest.Status.CLOSED if action == "close" else InstructorRequest.Status.RESOLVED
                item.response = form.cleaned_data["response"]
                item.reviewed_by = request.user
                item.reviewed_at = now
                item.save(update_fields=["status", "response", "reviewed_by", "reviewed_at"])

        if not form.errors:
            if action == "close":
                messages.success(request, "Слот закрыт. Расписание и бронирование обновлены.")
            else:
                messages.success(request, "Запрос обработан.")
            return redirect("admin_review_instructor_request", request_id=item.pk)

    pending = item.status == InstructorRequest.Status.PENDING
    matches_slot = item.matches_slot
    allocation = item.slot.allocation if pending and matches_slot else None
    return render(request, "crm/admin_instructor_request.html", {
        "item": item, "form": form, "pending": pending, "matches_slot": matches_slot,
        "can_close": pending and matches_slot and item.kind == InstructorRequest.Kind.ABSENCE,
        "can_edit": pending and matches_slot and allocation is None,
        "booking": allocation if allocation and allocation.status == Booking.Status.CONFIRMED else None,
        "is_held": allocation and allocation.status == Booking.Status.HOLD,
    })
