import re

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.text import normalize_newlines
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from .accounts import create_account
from .auth import administrator_required, client_required, current_client, instructor_required
from .bookings import create_booking
from .calendar_page import calendar_page, parse_month
from .forms import (
    DUPLICATE_PHONE, CalendarForm, ClientForm, ClientNotesForm, LoginForm, RegistrationForm, SlotForm,
    normalize_phone,
)
from .models import Account, Booking, Client, ClientCardChange, Slot, clean_name
from .scheduling import slot_version, validate_schedule


WORKSPACES = {
    Account.Role.ADMIN: "clients", Account.Role.INSTRUCTOR: "my_schedule", Account.Role.CLIENT: "portal",
}


@never_cache
@require_http_methods(["GET", "POST"])
def sign_in(request):
    if request.user.is_authenticated and request.user.role in WORKSPACES:
        return redirect(WORKSPACES[request.user.role])
    source = request.POST if request.method == "POST" else request.GET
    form = LoginForm(request.POST if request.method == "POST" else None)
    next_page = source.get("next", "")
    requested_role = source.get("role", "")
    role = requested_role if requested_role in WORKSPACES else ""
    if form.is_valid():
        account = authenticate(request, **form.cleaned_data)
        if account is None:
            form.add_error(None, "Проверьте ФИО и телефон.")
        elif role and role != account.role:
            form.add_error(None, "Выберите роль, которая указана в вашей учётной записи.")
        else:
            login(request, account)
            if url_has_allowed_host_and_scheme(next_page, {request.get_host()}, request.is_secure()):
                return redirect(next_page)
            return redirect(WORKSPACES[account.role])
    return render(request, "crm/login.html", {
        "form": form, "next_page": next_page, "login_role": role, "roles": Account.Role.choices,
    })


@never_cache
@require_http_methods(["GET", "POST"])
def register(request):
    if request.user.is_authenticated:
        return redirect(WORKSPACES[request.user.role])
    form = RegistrationForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            account = create_account(**form.cleaned_data, role=Account.Role.CLIENT, self_registration=True)
        except ValidationError as error:
            form.add_error("phone", error)
        else:
            login(request, account)
            messages.success(request, "Учётная запись клиента создана.")
            return redirect("portal")
    return render(request, "crm/register.html", {"form": form})


@require_POST
def sign_out(request):
    logout(request)
    return redirect("login")


@never_cache
@administrator_required
@require_GET
def clients(request):
    query = clean_name(request.GET.get("q", "")[:150])
    rows = Client.objects.order_by("name_for_search", "pk")
    if query:
        if re.fullmatch(r"\+?[0-9()\s-]+", query) and re.search(r"[0-9]", query):
            rows = rows.filter(phone__contains=normalize_phone(query).lstrip("+"))
        else:
            rows = rows.filter(name_for_search__contains=query.casefold())
    return render(request, "crm/clients.html", {"clients": rows, "query": query})


@never_cache
@administrator_required
@require_http_methods(["GET", "POST"])
def new_client(request):
    query = request.GET.get("q", "")[:150]
    is_phone = re.fullmatch(r"\+?[0-9()\s-]+", query) and re.search(r"[0-9]", query)
    initial = {"phone" if is_phone else "full_name": query}
    form = ClientForm(request.POST if request.method == "POST" else None, initial=initial)
    if form.is_valid():
        try:
            client = form.save()
        except IntegrityError:
            if not Client.objects.filter(phone=form.cleaned_data["phone"]).exists():
                raise
            form.add_error("phone", DUPLICATE_PHONE)
        else:
            messages.success(request, "Карточка клиента создана.")
            return redirect("client_card", client_id=client.pk)

    duplicate = None
    if "phone" in form.errors:
        duplicate = Client.objects.filter(phone=normalize_phone(request.POST.get("phone", "").strip())).first()
    return render(request, "crm/new_client.html", {"form": form, "duplicate": duplicate})


@never_cache
@administrator_required
@require_GET
def client_card(request, client_id):
    client = get_object_or_404(Client, pk=client_id)
    bookings = client.bookings.exclude(status=Booking.Status.HOLD).order_by("-created_at", "-pk")
    card_changes = client.card_changes.select_related("actor")
    return render(request, "crm/client_card.html", {
        "client": client, "bookings": bookings, "card_changes": card_changes,
    })


@never_cache
@administrator_required
@require_http_methods(["GET", "POST"])
def edit_client_notes(request, client_id):
    if request.method == "POST":
        with transaction.atomic():
            client = get_object_or_404(Client.objects.select_for_update(), pk=client_id)
            form = ClientNotesForm(request.POST, instance=client)
            # ModelForm validation updates its instance, so capture the saved state first.
            original = {name: getattr(client, name) for name in form.fields}
            if form.is_valid():
                changes = {
                    name: {"before": before, "after": form.cleaned_data[name]}
                    for name, before in original.items()
                    if normalize_newlines(before) != normalize_newlines(form.cleaned_data[name])
                }
                if changes:
                    form.save(commit=False).save(update_fields=changes.keys())
                    ClientCardChange.objects.create(client=client, actor=request.user, changes=changes)
        if form.is_valid():
            messages.success(request, "Заметки клиента сохранены.")
            return redirect("client_card", client_id=client.pk)
    else:
        client = get_object_or_404(Client, pk=client_id)
        form = ClientNotesForm(instance=client)
    return render(request, "crm/new_client.html", {"form": form, "editing_client": client})


@never_cache
@administrator_required
@require_GET
def schedule(request, client_id=None):
    client = get_object_or_404(Client, pk=client_id) if client_id else None
    return render_schedule(request, client=client)


@never_cache
@client_required
@require_GET
def portal_calendar(request):
    return render_schedule(request, client=current_client(request))


@never_cache
@instructor_required
@require_GET
def my_schedule(request):
    instructor = getattr(request.user, "instructor_profile", None)
    if instructor is None:
        raise PermissionDenied
    return render_schedule(request, instructor=instructor)


def render_schedule(request, client=None, instructor=None, transfer=None):
    filters = CalendarForm(request.GET, own_schedule=instructor is not None)
    now = timezone.now()
    slots = Slot.objects.with_availability(now).order_by("starts_at", "instructor__full_name", "pk")
    if instructor:
        slots = slots.filter(instructor=instructor)
    if transfer:
        slots = slots.exclude(pk=transfer.slot_id)
    filters.is_valid()
    selected_instructor = filters.cleaned_data.get("instructor")
    if selected_instructor:
        slots = slots.filter(instructor=selected_instructor)
    calendar_data = calendar_page(
        slots, now=now, day=filters.cleaned_data.get("day"),
        month=parse_month(request.GET.get("month", "")), instructor=selected_instructor,
    )
    if not filters["day"].value():
        filter_values = request.GET.copy()
        filter_values["day"] = calendar_data["calendar_day"].isoformat()
        filters = CalendarForm(filter_values, own_schedule=instructor is not None)
    return render(request, "crm/schedule.html", {
        **calendar_data, "client": client, "filters": filters,
        "own_schedule": instructor is not None, "manage_slots": client is None and instructor is None,
        "portal_calendar": request.user.role == Account.Role.CLIENT, "transfer": transfer,
    })


def selected_slot(slot_id, now=None):
    now = now if now is not None else timezone.now()
    return get_object_or_404(Slot.objects.with_availability(now), pk=slot_id)


@never_cache
@administrator_required
@require_http_methods(["GET", "POST"])
def manage_slot(request, slot_id=None):
    if request.method == "POST":
        with transaction.atomic():
            slot = selected_slot(slot_id) if slot_id else Slot()
            if slot_id and slot.allocation:
                messages.error(request, slot_edit_error(slot))
                return redirect("schedule")
            form = SlotForm(request.POST)
            if form.is_valid():
                data = form.cleaned_data
                version = slot_version(slot) if slot_id else ""
                if slot_id and not constant_time_compare(data["slot_version"], version):
                    messages.error(request, "Слот уже изменён. Откройте его заново и проверьте данные.")
                    return redirect("schedule")
                for field in ["instructor", "starts_at", "duration_minutes", "service", "blocked"]:
                    setattr(slot, field, data[field])
                other_slots = Slot.objects.filter(instructor=slot.instructor).exclude(pk=slot.pk)
                try:
                    validate_schedule([*other_slots, slot])
                except ValidationError as error:
                    form.add_error("start_time", error)
                else:
                    slot.save()
        if form.is_valid():
            messages.success(request, "Изменения слота сохранены." if slot_id else "Слот создан.")
            return redirect("schedule")
    else:
        initial = {"instructor": request.GET.get("instructor"), "day": request.GET.get("day")}
        if slot_id:
            slot = selected_slot(slot_id)
            if slot.allocation:
                messages.error(request, slot_edit_error(slot))
                return redirect("schedule")
            start = timezone.localtime(slot.starts_at)
            initial = {
                "instructor": slot.instructor, "day": start.date(), "start_time": start.time(),
                "duration_minutes": slot.duration_minutes, "service": slot.service, "blocked": slot.blocked,
                "slot_version": slot_version(slot),
            }
        form = SlotForm(initial=initial)
    return render(request, "crm/slot_form.html", {"form": form, "editing": slot_id is not None})


def slot_edit_error(slot):
    if slot.availability == Slot.Availability.HELD:
        return "Слот в резерве и пока недоступен для изменения."
    return "Занятый слот нельзя изменить."


SLOT_UNAVAILABLE = "Слот уже недоступен. Выберите другое время."
SLOT_CHANGED = "Расписание изменилось. Проверьте время и выберите слот заново."


@never_cache
@administrator_required
@require_http_methods(["GET", "POST"])
def confirm_booking(request, client_id, slot_id):
    client = get_object_or_404(Client, pk=client_id)
    error = SLOT_UNAVAILABLE
    if request.method == "POST":
        # IMMEDIATE lets concurrent confirmations read after the previous writer commits.
        with transaction.atomic():
            now = timezone.now()
            slot = selected_slot(slot_id, now)
            if slot.availability == Slot.Availability.AVAILABLE:
                if constant_time_compare(request.POST.get("slot_version", ""), slot_version(slot)):
                    create_booking(slot, client, request.user, now)
                    error = None
                else:
                    error = SLOT_CHANGED
        if error is None:
            messages.success(request, "Запись на занятие подтверждена.")
            return redirect("client_card", client_id=client.pk)
    else:
        slot = selected_slot(slot_id)
        if slot.availability == Slot.Availability.AVAILABLE:
            return render(request, "crm/confirm_booking.html", {
                "client": client, "slot": slot, "slot_version": slot_version(slot),
            })

    messages.error(request, error)
    return redirect("booking_schedule", client_id=client.pk)
