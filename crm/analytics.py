import calendar
from collections import defaultdict
from dataclasses import dataclass
from datetime import timedelta

from django import forms
from django.core.exceptions import PermissionDenied
from django.db.models import Count, DateTimeField, Q
from django.db.models.functions import Cast
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from .auth import role_required
from .models import Account, Booking, Instructor, Slot


CHART_TITLES = {
    "instructors": "Загрузка по инструкторам",
    "days": "Загрузка по дням",
    "free": "Свободные места по дням",
    "outcomes": "Результаты занятий",
}


class ReportFilters(forms.Form):
    start = forms.DateField(label="С даты", widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    end = forms.DateField(label="По дату", widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    instructor = forms.ModelChoiceField(label="Инструктор", required=False, empty_label="Все инструкторы",
                                        queryset=Instructor.objects.order_by("full_name"))
    chart = forms.ChoiceField(label="График", choices=CHART_TITLES.items())

    def clean(self):
        data = super().clean()
        if data.get("start") and data.get("end") and data["end"] < data["start"]:
            self.add_error("end", "Дата окончания должна быть не раньше начала периода.")
        return data


def percentage(used, capacity):
    return round(100 * used / capacity) if capacity else None


@dataclass
class SlotFigures:
    capacity: int = 0
    booked: int = 0
    held: int = 0
    free: int = 0
    blocked: int = 0
    next_free: Slot | None = None

    def add(self, slot, availability):
        if availability == Slot.Availability.BLOCKED:
            self.blocked += 1
            return
        self.capacity += 1
        if availability == Slot.Availability.BOOKED:
            self.booked += 1
        elif availability == Slot.Availability.HELD:
            self.held += 1
        elif availability == Slot.Availability.AVAILABLE:
            self.free += 1
            if self.next_free is None:
                self.next_free = slot

    @property
    def load(self):
        return percentage(self.booked, self.capacity)


def lesson_outcomes(start, end, instructor):
    # Cancellations and transfers keep the original lesson date and instructor, even if a freed slot is edited.
    outcomes = Booking.objects.annotate(lesson_start=Cast("slot_snapshot__starts_at", DateTimeField())).filter(
        lesson_start__date__range=(start, end)
    )
    if instructor:
        outcomes = outcomes.filter(slot_snapshot__instructor_id=str(instructor.pk))
    return outcomes.aggregate(
        completed=Count("pk", filter=Q(completed_at__isnull=False)),
        no_show=Count("pk", filter=Q(attendance=Booking.Attendance.NO_SHOW, status=Booking.Status.CONFIRMED)),
        cancelled=Count("pk", filter=Q(status=Booking.Status.CANCELLED)),
    )


def build_report(start, end, instructor, now, *, include_outcomes=True):
    slots = Slot.objects.with_availability(now).filter(starts_at__date__range=(start, end)).order_by("starts_at")
    instructors = Instructor.objects.order_by("full_name", "pk")
    if instructor:
        slots = slots.filter(instructor=instructor)
        instructors = instructors.filter(pk=instructor.pk)

    total = SlotFigures()
    by_day = defaultdict(SlotFigures)
    by_instructor = defaultdict(SlotFigures, {person: SlotFigures() for person in instructors})
    for slot in slots.iterator(chunk_size=500):
        day = timezone.localtime(slot.starts_at).date()
        availability = slot.availability
        for figures in (total, by_day[day], by_instructor[slot.instructor]):
            figures.add(slot, availability)

    data = {
        "start": start, "end": end,
        "slots": total,
        "by_day": sorted(by_day.items()),
        "by_instructor": by_instructor.items(),
        "has_slots": bool(by_day),
    }
    if include_outcomes:
        data["outcomes"] = lesson_outcomes(start, end, instructor)
    return data


def count_axis(peak):
    """Choose whole-number steps of 1, 2 or 5 times a power of ten."""
    rough_step = max(1, (peak + 4) // 5)
    magnitude = 10 ** (len(str(rough_step)) - 1)
    step = next(multiple * magnitude for multiple in (1, 2, 5, 10)
                if multiple * magnitude >= rough_step)
    maximum = max(step, ((peak + step - 1) // step) * step)
    return maximum, range(0, maximum + 1, step)


def build_daily_chart(kind, data):
    booked = kind == "days"
    axis_title = "Подтверждённые брони, шт." if booked else "Свободные слоты, шт."
    caption = ("Количество подтверждённых броней по дате занятия."
               if booked else "Количество предстоящих слотов, доступных для записи.")
    calendar_days = (data["end"] - data["start"]).days + 1
    by_day = dict(data["by_day"])
    days = by_day.keys()
    if by_day and calendar_days <= 366:
        days = (data["start"] + timedelta(days=offset) for offset in range(calendar_days))
    elif by_day and calendar_days > len(by_day):
        caption += " По горизонтали показаны только даты расписания. В пропущенные дни значение равно нулю."

    rows = []
    empty_day = SlotFigures()
    for day in days:
        figures = by_day.get(day, empty_day)
        value = figures.booked if booked else figures.free
        detail = str(value)
        if booked and figures.capacity:
            detail = f"{value} из {figures.capacity} · {figures.load}%"
        rows.append((day.strftime("%d.%m.%Y"), value, detail))
    maximum, ticks = count_axis(max((value for _, value, _ in rows), default=0))
    return {"title": CHART_TITLES[kind], "caption": caption, "kind": kind, "axis_title": axis_title,
            "rows": rows, "maximum": maximum, "ticks": ticks}


def build_chart(kind, data):
    if kind in {"days", "free"}:
        return build_daily_chart(kind, data)
    rows = []
    if kind == "outcomes":
        caption = "Количество отмеченных результатов за период по дате исходного занятия."
        if any(data["outcomes"].values()):
            for key, label in (("completed", "Проведено"), ("no_show", "Неявки"), ("cancelled", "Отменено")):
                count = data["outcomes"][key]
                rows.append((label, count, str(count)))
    else:
        caption = "Доля подтверждённых броней среди открытых слотов. Рядом с процентом указаны занятые и открытые слоты."
        for person, figures in data["by_instructor"]:
            if not (figures.capacity or figures.blocked):
                continue
            value = figures.load
            detail = f"{value}% · {figures.booked} из {figures.capacity}" if value is not None else "Нет открытых слотов"
            rows.append((str(person), value, detail))

    maximum = 100 if kind == "instructors" else max((row[1] for row in rows), default=0)
    return {"title": CHART_TITLES[kind], "caption": caption, "rows": rows, "maximum": maximum, "kind": kind}


def period_parameters(query):
    today = timezone.localdate()
    params = query.copy()
    params.setdefault("start", today.replace(day=1).isoformat())
    params.setdefault("end", today.replace(day=calendar.monthrange(today.year, today.month)[1]).isoformat())
    params.setdefault("chart", "instructors")
    return params


@never_cache
@role_required(Account.Role.ADMIN, Account.Role.MANAGER)
@require_GET
def report(request):
    params = period_parameters(request.GET)
    is_admin = request.user.role == Account.Role.ADMIN
    if is_admin and params["chart"] == "outcomes":
        raise PermissionDenied
    form = ReportFilters(params)
    if is_admin:
        form.fields["chart"].choices = [(key, title) for key, title in CHART_TITLES.items() if key != "outcomes"]
    context = {"form": form, "can_open_schedule": is_admin}
    if form.is_valid():
        filters = form.cleaned_data
        kind = filters["chart"]
        data = build_report(filters["start"], filters["end"], filters["instructor"], timezone.now(),
                            include_outcomes=(kind == "outcomes"))
        context.update(data, chart=build_chart(kind, data), selected=filters["instructor"])
    return render(request, "crm/analytics.html", context)
