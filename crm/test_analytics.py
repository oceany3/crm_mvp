from datetime import date, datetime, timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .analytics import build_report
from .models import Account, Booking, BookingChange, Client, Instructor, RentalDay, Slot


class AnalyticsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = Account.objects.create(full_name="Соколова Анна", role="admin", phone="+79000000011")
        cls.manager = Account.objects.create(full_name="Морозова Елена", role=Account.Role.MANAGER, phone="+79000000013")
        cls.customer = Account.objects.create(full_name="Волкова Мария", role="client", phone="+79000000012")
        cls.card = Client.objects.create(full_name=cls.customer.full_name, phone=cls.customer.phone, account=cls.customer)
        cls.first = Instructor.objects.create(full_name="Орлов Илья")
        cls.second = Instructor.objects.create(full_name="Лесина Виктория")
        cls.day = date(2031, 2, 5)
        cls.now = timezone.make_aware(datetime(2031, 2, 5, 10))

    def slot(self, hour, instructor=None, **extra):
        return Slot.objects.create(
            starts_at=self.now.replace(hour=hour), instructor=instructor or self.first,
            duration_minutes=45, service=Slot.Service.SKI, **extra,
        )

    def book(self, slot, **extra):
        return Booking.objects.create(slot=slot, client=self.card, created_by=self.admin, **extra)

    def report(self, instructor=None, start=None, end=None):
        return build_report(start or self.day, end or self.day, instructor, self.now)

    def test_capacity_filters_expiry_past_slots_and_local_date_boundaries(self):
        self.slot(9)
        self.book(self.slot(10))
        self.slot(11)
        self.book(self.slot(12), status="hold", expires_at=self.now + timedelta(minutes=2))
        self.book(self.slot(13), status="hold", expires_at=self.now)
        self.slot(14, blocked=True)
        self.slot(0, self.second)
        self.book(Slot.objects.create(starts_at=self.now.replace(hour=0) + timedelta(days=1), instructor=self.first,
                                     duration_minutes=30, service=Slot.Service.SKI))
        self.slot(23, self.second)
        data = self.report(self.first)
        summary = data["slots"]
        self.assertEqual((summary.capacity, summary.booked, summary.held, summary.free, summary.blocked, summary.load),
                         (5, 1, 1, 2, 1, 20))
        self.assertEqual(summary.next_free.starts_at, self.now.replace(hour=11))
        self.assertEqual(len(data["by_day"]), 1)
        self.assertEqual(len(dict(data["by_instructor"])), 1)
        self.assertEqual(self.report()["slots"].capacity, 7)
        self.assertEqual(self.report()["slots"].free, 3)

    def test_chart_selection_applies_dates_instructor_and_correct_units(self):
        self.book(self.slot(11))
        self.slot(12)
        self.book(self.slot(13, self.second), status=Booking.Status.CANCELLED)
        self.slot(14, self.second, blocked=True)
        params = {"start": self.day, "end": self.day}
        url = reverse("analytics")
        with patch("crm.analytics.timezone.now", return_value=self.now):
            self.client.force_login(self.admin)
            instructors = self.client.get(url, params)
            self.assertContains(instructors, "50% · 1 из 2")
            self.assertEqual(instructors.context["chart"]["maximum"], 100)
            filtered = {**params, "instructor": self.first.pk}
            daily = self.client.get(url, {**filtered, "chart": "days"})
            self.assertEqual([(label, value) for label, value, _ in daily.context["chart"]["rows"]],
                             [("05.02.2031", 1)])
            free = self.client.get(url, {**filtered, "chart": "free"})
            self.assertEqual([(label, value) for label, value, _ in free.context["chart"]["rows"]],
                             [("05.02.2031", 1)])
            self.client.force_login(self.manager)
            outcomes = self.client.get(url, {**params, "chart": "outcomes"})
            self.assertEqual(outcomes.context["chart"]["rows"],
                             [("Проведено", 0, "0"), ("Неявки", 0, "0"), ("Отменено", 1, "1")])
            outcomes = self.client.get(url, {**filtered, "chart": "outcomes"})
            self.assertEqual(outcomes.context["chart"]["rows"], [])
            self.assertContains(outcomes, "нет отмеченных результатов")

    def test_daily_charts_count_slots_and_keep_empty_calendar_days_on_the_x_axis(self):
        self.book(self.slot(11))
        self.slot(12)
        self.book(self.slot(13), status=Booking.Status.HOLD, expires_at=self.now + timedelta(minutes=5))
        last_day = self.day + timedelta(days=2)
        for hour in (11, 12):
            slot = Slot.objects.create(instructor=self.first, starts_at=self.now.replace(hour=hour) + timedelta(days=2),
                                       duration_minutes=45, service=Slot.Service.SKI)
            self.book(slot)
        params = {"start": self.day, "end": last_day, "instructor": self.first.pk}
        with patch("crm.analytics.timezone.now", return_value=self.now):
            self.client.force_login(self.admin)
            for kind, counts in [("days", [1, 0, 2]), ("free", [1, 0, 0])]:
                with self.subTest(kind=kind):
                    page = self.client.get(reverse("analytics"), {**params, "chart": kind})
                    chart = page.context["chart"]
                    self.assertEqual([label for label, _, _ in chart["rows"]],
                                     ["05.02.2031", "06.02.2031", "07.02.2031"])
                    self.assertEqual([value for _, value, _ in chart["rows"]], counts)
                    self.assertGreaterEqual(chart["maximum"], max(counts))
                    ticks = list(chart["ticks"])
                    self.assertEqual((ticks[0], ticks[-1]), (0, chart["maximum"]))
                    self.assertTrue(all(isinstance(tick, int) for tick in ticks))
                    self.assertContains(page, "06.02.2031")
                    self.assertContains(page, chart["axis_title"])

    def test_outcomes_follow_saved_lesson_day_and_instructor_after_cancellation(self):
        original = self.slot(0)
        self.book(original, status=Booking.Status.CANCELLED)
        original.instructor = self.second
        original.starts_at += timedelta(days=2)
        original.save()
        self.book(self.slot(1), attendance=Booking.Attendance.NO_SHOW)
        self.book(self.slot(2), completed_at=self.now)
        self.book(self.slot(3), status=Booking.Status.MOVED)
        self.assertEqual(self.report(self.first)["outcomes"], {"cancelled": 1, "completed": 1, "no_show": 1})
        self.assertEqual(self.report(self.second)["outcomes"], {"cancelled": 0, "completed": 0, "no_show": 0})

    def test_completion_is_audited_idempotently_after_lesson_and_preserves_lateness(self):
        now = timezone.now()
        slot = self.slot(11)
        slot.starts_at = now + timedelta(hours=1)
        slot.save()
        future = self.book(slot)
        self.client.force_login(self.admin)
        self.client.post(reverse("complete_booking", args=[future.pk]))
        future.refresh_from_db()
        self.assertIsNone(future.completed_at)
        past = self.slot(9)
        past.starts_at = now - timedelta(hours=2)
        past.save()
        booking = self.book(past, attendance=Booking.Attendance.LATE)
        target = reverse("complete_booking", args=[booking.pk])
        self.assertEqual(self.client.get(target).status_code, 405)
        self.client.post(target)
        self.client.post(target)
        booking.refresh_from_db()
        self.assertGreaterEqual(booking.completed_at, now)
        self.assertEqual(booking.attendance, Booking.Attendance.LATE)
        change = booking.changes.get()
        self.assertEqual((change.action, change.actor), (BookingChange.Action.COMPLETE, self.admin))
        self.assertContains(self.client.get(reverse("client_card", args=[self.card.pk])), "Проведено · Опоздание")
        for action in ("cancel", "move", "no_show"):
            url = reverse("confirm_transfer", args=[booking.pk, self.slot(14).pk]) if action == "move" else reverse("change_booking", args=[booking.pk, action])
            self.client.post(url, {"reason": "Проверка"})
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)
        self.assertEqual(booking.changes.count(), 1)

    def test_period_validation_empty_report_and_role_boundaries(self):
        self.client.force_login(self.admin)
        url = reverse("analytics")
        self.assertContains(self.client.get(url, {"start": "2031-01-02", "end": "2031-01-01"}), "не раньше")
        self.assertContains(self.client.get(url, {"instructor": "bad-id"}), 'id_instructor_error')
        self.assertContains(self.client.get(url), "слоты не запланированы")
        self.assertContains(self.client.get(url), "Здесь появятся данные проката")
        self.assertContains(self.client.get(url, {"chart": "unknown"}), 'id_chart_error')
        self.client.force_login(self.customer)
        self.assertEqual(self.client.get(url).status_code, 403)
        booking = self.book(self.slot(12))
        self.assertEqual(self.client.post(reverse("complete_booking", args=[booking.pk])).status_code, 403)

    def test_rental_placeholder_preserves_previous_data_and_has_no_inputs_or_metrics(self):
        self.client.force_login(self.admin)
        row = RentalDay.objects.create(day=self.day, equipment="tube", capacity=19, issued=7)
        call_command("seed_demo", stdout=StringIO())
        response = self.client.get(reverse("analytics"), {"start": self.day, "end": self.day, "equipment": "tube"})
        self.assertContains(response, "Здесь появятся данные проката")
        for text in ("Фактически выдано", "Тюбинг</option>", 'name="equipment"', "/analytics/rental/"):
            self.assertNotContains(response, text)
        self.assertEqual(self.client.post("/analytics/rental/new/").status_code, 404)
        self.assertEqual(self.client.post(f"/analytics/rental/{row.pk}/", {"issued": 9}).status_code, 404)
        row.refresh_from_db()
        self.assertEqual(row.issued, 7)
        self.assertEqual(RentalDay.objects.count(), 1)
