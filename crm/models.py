from datetime import datetime, timedelta
from uuid import uuid4

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Prefetch, Q
from django.utils import timezone

from .scheduling import slot_version


def clean_name(value):
    return " ".join(value.split())


class Account(AbstractBaseUser):
    class Role(models.TextChoices):
        ADMIN = "admin", "Администратор"
        INSTRUCTOR = "instructor", "Инструктор"
        CLIENT = "client", "Клиент"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    full_name = models.CharField(max_length=150)
    phone = models.CharField(max_length=16, unique=True)
    role = models.CharField(max_length=12, choices=Role.choices)
    is_active = models.BooleanField(default=True)

    USERNAME_FIELD = "phone"
    objects = BaseUserManager()


class Client(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    full_name = models.CharField("ФИО", max_length=150)
    name_for_search = models.CharField(max_length=450, editable=False)
    phone = models.CharField("Телефон", max_length=16, unique=True)
    account = models.OneToOneField(
        Account, on_delete=models.PROTECT, null=True, blank=True, related_name="client_profile",
    )
    source = models.CharField("Источник", max_length=150, blank=True)
    equipment_note = models.TextField("Заметка о снаряжении", max_length=2000, blank=True)
    comment = models.TextField("Комментарий", max_length=2000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        self.full_name = clean_name(self.full_name)
        self.name_for_search = self.full_name.casefold()
        if kwargs.get("update_fields") and "full_name" in kwargs["update_fields"]:
            kwargs["update_fields"] = {*kwargs["update_fields"], "name_for_search"}
        super().save(*args, **kwargs)


class Instructor(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    full_name = models.CharField(max_length=150)
    phone = models.CharField("Телефон", max_length=16, unique=True, null=True, blank=True)
    account = models.OneToOneField(
        Account, on_delete=models.PROTECT, null=True, blank=True, related_name="instructor_profile",
    )

    def __str__(self):
        return self.full_name


class SlotQuerySet(models.QuerySet):
    def with_availability(self, now):
        active = Booking.objects.active_at(now).select_related("client")
        return self.select_related("instructor").prefetch_related(
            Prefetch("bookings", queryset=active, to_attr="active_bookings"),
        )


class Slot(models.Model):
    class Availability(models.TextChoices):
        AVAILABLE = "available", "Свободен"
        BOOKED = "booked", "Занят"
        HELD = "held", "В резерве"
        BLOCKED = "blocked", "Недоступен"

    id = models.UUIDField(primary_key=True, default=uuid4, editable=False)
    instructor = models.ForeignKey(Instructor, on_delete=models.PROTECT)
    starts_at = models.DateTimeField(db_index=True)
    duration_minutes = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    service = models.CharField(max_length=150)
    blocked = models.BooleanField(default=False)
    objects = SlotQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["instructor", "starts_at"], name="one_slot_per_start"),
        ]

    @property
    def ends_at(self):
        return self.starts_at + timedelta(minutes=self.duration_minutes)

    @property
    def version(self):
        return slot_version(self)

    @property
    def allocation(self):
        bookings = getattr(self, "active_bookings", None)
        if bookings is None:
            return self.bookings.active_at(timezone.now()).first()
        return bookings[0] if bookings else None

    @property
    def availability(self):
        booking = self.allocation
        if booking:
            if booking.status == Booking.Status.HOLD:
                return self.Availability.HELD
            return self.Availability.BOOKED
        if self.blocked:
            return self.Availability.BLOCKED
        return self.Availability.AVAILABLE


class BookingQuerySet(models.QuerySet):
    def active_at(self, now):
        return self.filter(Q(status="confirmed") | Q(status="hold", expires_at__gt=now))


class Booking(models.Model):
    class Status(models.TextChoices):
        HOLD = "hold", "В резерве"
        CONFIRMED = "confirmed", "Подтверждена"
        CANCELLED = "cancelled", "Отменена"
        MOVED = "moved", "Перенесена"

    class Attendance(models.TextChoices):
        NO_SHOW = "no_show", "Неявка"
        LATE = "late", "Опоздание"

    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="bookings")
    slot = models.ForeignKey(Slot, on_delete=models.PROTECT, related_name="bookings")
    created_by = models.ForeignKey(Account, on_delete=models.PROTECT)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.CONFIRMED)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    attendance = models.CharField(max_length=12, choices=Attendance.choices, blank=True)
    slot_snapshot = models.JSONField(default=dict, editable=False)
    objects = BookingQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["slot"], condition=Q(status__in=["hold", "confirmed"]), name="one_live_booking_per_slot",
            ),
            models.CheckConstraint(
                condition=Q(status="hold", expires_at__isnull=False)
                | (~Q(status="hold") & Q(expires_at__isnull=True)),
                name="expiry_only_for_hold",
            ),
        ]

    def save(self, *args, **kwargs):
        if self._state.adding:
            slot = self.slot
            self.slot_snapshot = {
                "starts_at": slot.starts_at.isoformat(),
                "duration_minutes": slot.duration_minutes,
                "instructor": slot.instructor.full_name,
                "service": slot.service,
            }
        super().save(*args, **kwargs)

    @property
    def starts_at(self):
        return datetime.fromisoformat(self.slot_snapshot["starts_at"])

    @property
    def ends_at(self):
        return self.starts_at + timedelta(minutes=self.slot_snapshot["duration_minutes"])


class BookingChange(models.Model):
    class Action(models.TextChoices):
        CANCEL = "cancel", "Отмена"
        MOVE = "move", "Перенос"
        NO_SHOW = "no_show", "Неявка"
        LATE = "late", "Опоздание"

    class Initiator(models.TextChoices):
        CLIENT = "client", "Клиент"
        PARK = "park", "Парк или инструктор"

    booking = models.ForeignKey(Booking, on_delete=models.PROTECT, related_name="changes")
    actor = models.ForeignKey(Account, on_delete=models.PROTECT)
    action = models.CharField(max_length=12, choices=Action.choices)
    reason = models.CharField(max_length=250, blank=True)
    comment = models.TextField(max_length=2000, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    initiator = models.CharField(max_length=12, choices=Initiator.choices, blank=True)
    late_cancellation = models.BooleanField(default=False)
    replacement = models.ForeignKey(Booking, on_delete=models.PROTECT, null=True, blank=True, related_name="+")


class InstructorRequest(models.Model):
    class Kind(models.TextChoices):
        ADJUSTMENT = "adjustment", "Изменение расписания"
        ABSENCE = "absence", "Не смогу провести занятие"

    class Status(models.TextChoices):
        PENDING = "pending", "Ожидает рассмотрения"
        RESOLVED = "resolved", "Обработан"
        CLOSED = "closed", "Слот закрыт"

    instructor = models.ForeignKey(Instructor, on_delete=models.PROTECT)
    slot = models.ForeignKey(Slot, on_delete=models.PROTECT)
    starts_at = models.DateTimeField()
    duration_minutes = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=12, choices=Kind.choices)
    note = models.TextField(blank=True, max_length=500)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.PENDING)
    created_at = models.DateTimeField(auto_now_add=True)
    response = models.TextField(blank=True, max_length=500)
    reviewed_by = models.ForeignKey(Account, on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["instructor", "slot", "starts_at", "duration_minutes", "kind"],
                condition=Q(status="pending"),
                name="one_pending_instructor_request",
            ),
        ]

    @property
    def ends_at(self):
        return self.starts_at + timedelta(minutes=self.duration_minutes)

    @property
    def matches_slot(self):
        return (
            self.instructor_id == self.slot.instructor_id
            and self.starts_at == self.slot.starts_at
            and self.duration_minutes == self.slot.duration_minutes
        )


class ClientCardChange(models.Model):
    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="card_changes")
    actor = models.ForeignKey(Account, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    changes = models.JSONField()

    class Meta:
        ordering = ["-created_at", "-pk"]

    @property
    def field_changes(self):
        return [
            (Client._meta.get_field(name).verbose_name, values["before"], values["after"])
            for name, values in self.changes.items()
        ]
