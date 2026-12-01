import calendar
import re
from collections import defaultdict
from datetime import date
from urllib.parse import urlencode

from django.utils import timezone

from .models import Slot


def parse_month(value):
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}", value):
        try:
            return date.fromisoformat(value + "-01")
        except ValueError:
            pass
    return None


def month_link(month, instructor, day=None):
    query = {"month": month.isoformat()[:7]}
    if instructor:
        query["instructor"] = instructor.pk
    if day:
        query["day"] = day.isoformat()
    return "?" + urlencode(query)


def adjacent_month(month, offset):
    year, index = divmod(month.year * 12 + month.month - 1 + offset, 12)
    if 1 <= year <= date.max.year:
        return date(year, index + 1, 1)
    return None


def calendar_page(slots, *, now, day, month, instructor):
    today = timezone.localtime(now).date()
    if day is None and month is None:
        start = slots.filter(starts_at__gte=now).order_by("starts_at").values_list("starts_at", flat=True).first()
        if start is None:
            start = slots.order_by("-starts_at").values_list("starts_at", flat=True).first()
        day = timezone.localtime(start).date() if start else today

    month = day.replace(day=1) if day else month
    calendar_weeks = calendar.Calendar().monthdayscalendar(month.year, month.month)
    end = month.replace(day=calendar.monthrange(month.year, month.month)[1])
    by_day = defaultdict(list)
    for slot in slots.filter(starts_at__date__range=(month, end)):
        by_day[timezone.localtime(slot.starts_at).date()].append(slot)

    if day is None:
        day = next((scheduled for scheduled in by_day if scheduled >= today), None)
        day = day or next(iter(by_day), today if month <= today <= end else month)

    weeks = []
    for week in calendar_weeks:
        cells = []
        for number in week:
            if not number:
                cells.append(None)
                continue
            cell_date = month.replace(day=number)
            day_slots = by_day[cell_date]
            cells.append({
                "date": cell_date,
                "url": month_link(month, instructor, cell_date) + "#day-schedule",
                "total": len(day_slots),
                "free": sum(slot.availability == Slot.Availability.AVAILABLE for slot in day_slots),
            })
        weeks.append(cells)

    previous, following = (adjacent_month(month, offset) for offset in (-1, 1))
    return {
        "calendar_month": month, "calendar_day": day, "calendar_today": today,
        "calendar_weeks": weeks, "slots": by_day[day],
        "previous_month_url": month_link(previous, instructor) if previous else "",
        "next_month_url": month_link(following, instructor) if following else "",
        "today_url": month_link(today, instructor, today),
        "selected_instructor": instructor,
    }
