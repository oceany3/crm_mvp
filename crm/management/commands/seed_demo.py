from collections import defaultdict
from datetime import datetime
from uuid import NAMESPACE_URL, uuid5

from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from crm import demo_data
from crm.forms import PhoneField
from crm.models import Account, Client, Instructor, Slot
from crm.scheduling import validate_schedule


def ensure_demo_record(model, key, **fields):
    record_id = uuid5(NAMESPACE_URL, f"crm-mvp-local-demo/uc-03/{key}")
    record = model.objects.filter(pk=record_id).first()
    if record is not None:
        return record
    record = model(pk=record_id, **fields)
    if isinstance(record, Account):
        record.set_unusable_password()
    record.full_clean()
    record.save(force_insert=True)
    return record


def ensure_demo_instructor(key, data, phone_field):
    phone = phone_field.clean(data["phone"])
    instructor = ensure_demo_record(Instructor, key, full_name=data["full_name"], phone=phone)
    if instructor.account_id is None:
        instructor.phone = instructor.phone or phone
        instructor.account = ensure_demo_record(
            Account, f"{key}-account", full_name=instructor.full_name,
            phone=instructor.phone, role=Account.Role.INSTRUCTOR,
        )
        instructor.full_clean()
        instructor.save(update_fields=["account", "phone"])
    return instructor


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
        administrator = demo_data.ADMINISTRATOR
        client = demo_data.CLIENT
        phone_field = PhoneField()
        ensure_demo_record(
            Account, "administrator", full_name=administrator["full_name"],
            phone=phone_field.clean(administrator["phone"]), role=Account.Role.ADMIN,
        )
        ensure_demo_record(
            Client, "client", full_name=client["full_name"], phone=phone_field.clean(client["phone"]),
        )
        instructors = {"instructor": ensure_demo_instructor("instructor", demo_data.INSTRUCTOR, phone_field)}
        for key, data in demo_data.EXTRA_INSTRUCTORS.items():
            instructors[key] = ensure_demo_instructor(f"instructor/{key}", data, phone_field)

        slots = defaultdict(list)
        for key, values in demo_data.SLOTS.items():
            starts_at = timezone.make_aware(datetime.fromisoformat(values["start"]))
            instructor_key = values.get("instructor", "instructor")
            if instructor_key not in instructors:
                raise ValueError(f"У слота {key} указан неизвестный инструктор.")
            slot = ensure_demo_record(
                Slot, f"slot/{key}", instructor=instructors[instructor_key], starts_at=starts_at,
                duration_minutes=values.get("duration_minutes", 60),
                service=values.get("service", "Индивидуальное занятие"),
            )
            slots[slot.instructor_id].append(slot)

        for instructor_slots in slots.values():
            validate_schedule(instructor_slots)
