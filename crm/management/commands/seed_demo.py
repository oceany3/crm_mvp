from collections import defaultdict
from datetime import datetime, timedelta
from uuid import NAMESPACE_URL, uuid5

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from crm import demo_data
from crm.forms import PhoneField
from crm.models import Account, Booking, BookingChange, Client, Instructor, Slot
from crm.scheduling import validate_schedule


def ensure_demo_record(model, key, **fields):
    record_id = uuid5(NAMESPACE_URL, f"crm-mvp-local-demo/uc-03/{key}")
    record = model.objects.filter(pk=record_id).first()
    if record is not None:
        return record, False
    record = model(pk=record_id, **fields)
    if isinstance(record, Account):
        record.set_unusable_password()
    record.full_clean()
    record.save(force_insert=True)
    return record, True


def ensure_demo_instructor(key, data, phone_field):
    phone = phone_field.clean(data["phone"])
    instructor, _ = ensure_demo_record(Instructor, key, full_name=data["full_name"], phone=phone)
    if instructor.account_id is None:
        instructor.phone = instructor.phone or phone
        instructor.account, _ = ensure_demo_record(
            Account, f"{key}-account", full_name=instructor.full_name,
            phone=instructor.phone, role=Account.Role.INSTRUCTOR,
        )
        instructor.full_clean()
        instructor.save(update_fields=["account", "phone"])
    return instructor


def seed_lesson_outcome(slot, outcome, client, administrator):
    status = Booking.Status.CONFIRMED
    completed_at = None
    attendance = ""
    event_time = slot.ends_at
    initiator = reason = ""
    if outcome == BookingChange.Action.COMPLETE:
        completed_at = event_time
    elif outcome == BookingChange.Action.NO_SHOW:
        attendance = Booking.Attendance.NO_SHOW
    elif outcome == BookingChange.Action.CANCEL:
        status = Booking.Status.CANCELLED
        initiator = BookingChange.Initiator.CLIENT
        reason = "Клиент заранее отменил занятие"
        event_time = slot.starts_at - timedelta(hours=2)
    else:
        raise ValueError(f"Неизвестный результат демозанятия: {outcome}")

    booking = Booking.objects.create(
        slot=slot, client=client, created_by=administrator, status=status,
        attendance=attendance, completed_at=completed_at,
    )
    event = BookingChange.objects.create(
        booking=booking, actor=administrator, action=outcome, initiator=initiator, reason=reason,
    )
    Booking.objects.filter(pk=booking.pk).update(created_at=slot.starts_at - timedelta(days=1))
    BookingChange.objects.filter(pk=event.pk).update(created_at=event_time)


class Command(BaseCommand):
    help = "Подготовить вымышленные данные для демонстрации CRM."

    def handle(self, *args, **options):
        try:
            with transaction.atomic():
                self.seed()
        except (ValidationError, ValueError) as error:
            raise CommandError(f"Проверьте значения в crm/demo_data.py. {error}") from error
        self.stdout.write(self.style.SUCCESS("Демоданные готовы. Существующие записи сохранены."))

    def seed(self):
        phone_field = PhoneField()
        administrator, _ = ensure_demo_record(
            Account, "administrator", full_name=demo_data.ADMINISTRATOR["full_name"],
            phone=phone_field.clean(demo_data.ADMINISTRATOR["phone"]), role=Account.Role.ADMIN,
        )
        ensure_demo_record(
            Account, "manager", full_name=demo_data.MANAGER["full_name"],
            phone=phone_field.clean(demo_data.MANAGER["phone"]), role=Account.Role.MANAGER,
        )
        ensure_demo_record(
            Client, "client", full_name=demo_data.CLIENT["full_name"], phone=phone_field.clean(demo_data.CLIENT["phone"]),
        )
        report_client, new_report_client = ensure_demo_record(
            Client, "report-client", full_name=demo_data.REPORT_CLIENT["full_name"],
            phone=phone_field.clean(demo_data.REPORT_CLIENT["phone"]),
        )
        instructors = {"instructor": ensure_demo_instructor("instructor", demo_data.INSTRUCTOR, phone_field)}
        for key, data in demo_data.EXTRA_INSTRUCTORS.items():
            instructors[key] = ensure_demo_instructor(f"instructor/{key}", data, phone_field)

        slots = defaultdict(list)
        history_dates = []
        for key, values in demo_data.SLOTS.items():
            starts_at = timezone.make_aware(datetime.fromisoformat(values["start"]))
            instructor_key = values.get("instructor", "instructor")
            if instructor_key not in instructors:
                raise ValueError(f"У слота {key} указан неизвестный инструктор.")
            slot, created = ensure_demo_record(
                Slot, f"slot/{key}", instructor=instructors[instructor_key], starts_at=starts_at,
                duration_minutes=values.get("duration_minutes", 60),
                service=values.get("service", Slot.Service.MIXED),
            )
            slots[slot.instructor_id].append(slot)
            if values.get("outcome"):
                history_dates.append(slot.starts_at)
                if created:
                    seed_lesson_outcome(slot, values["outcome"], report_client, administrator)

        for instructor_slots in slots.values():
            validate_schedule(instructor_slots)
        if new_report_client and history_dates:
            Client.objects.filter(pk=report_client.pk).update(created_at=min(history_dates) - timedelta(days=2))
