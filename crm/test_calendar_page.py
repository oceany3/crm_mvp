from datetime import datetime
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Account, Client, Slot


class CalendarPageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", stdout=StringIO())
        cls.admin = Account.objects.get(role=Account.Role.ADMIN)
        cls.trainer = Account.objects.get(phone="+70000000005")

    def test_month_grid_and_day_selection(self):
        self.client.force_login(self.admin)
        result = self.client.get(reverse("schedule"), {"day": "2026-12-05"})
        self.assertContains(result, '<table class="month-grid"')
        self.assertContains(result, "Декабрь 2026")
        self.assertContains(result, "11:00–12:00")
        self.assertContains(result, "Виктория Лесина")
        self.assertEqual(len(result.context["slots"]), 4)
        january = self.client.get(reverse("schedule"), {"month": "2027-01"})
        self.assertContains(january, "Январь 2027")
        self.assertContains(january, "12:00–13:00")
        self.assertContains(january, 'value="2027-01-03"')

    @patch("django.utils.timezone.now", return_value=timezone.make_aware(datetime(2026, 12, 4, 9)))
    def test_instructor_filter_limits_day_and_month_counts(self, _now):
        client = Account.objects.create(full_name="Клиент Проверки", phone="+79190001010", role=Account.Role.CLIENT)
        Client.objects.create(full_name=client.full_name, phone=client.phone, account=client)
        self.client.force_login(client)
        profile = self.trainer.instructor_profile
        response = self.client.get(reverse("portal_calendar"), {"day": "2026-12-05", "instructor": profile.pk})
        self.assertEqual([slot.instructor_id for slot in response.context["slots"]], [profile.pk] * 2)
        self.assertContains(response, "свободных мест 2")
        self.assertIn(str(profile.pk), response.context["next_month_url"])

    def test_instructor_entry_leads_to_own_schedule_and_requests(self):
        url = reverse("login")
        self.assertContains(self.client.get(url, {"role": "instructor"}), "Вход для инструктора")
        credentials = {"full_name": self.trainer.full_name, "phone": self.trainer.phone}
        wrong_role = self.client.post(url, dict(credentials, role="client"))
        self.assertContains(wrong_role, "Выберите роль")
        response = self.client.post(url, dict(credentials, role="instructor"), follow=True)
        self.assertContains(response, "Моё расписание")
        self.assertContains(response, "Мои запросы")
        self.assertContains(response, "Сообщить об изменении")
        self.assertTrue(all(slot.instructor_id == self.trainer.instructor_profile.pk for slot in response.context["slots"]))

    def test_day_uses_moscow_time_near_midnight(self):
        self.client.force_login(self.admin)
        local_start = timezone.make_aware(datetime(2026, 12, 10, 0, 30))
        slot = Slot.objects.create(
            starts_at=local_start, duration_minutes=60, service="Индивидуальное занятие",
            instructor=self.trainer.instructor_profile,
        )
        response = self.client.get(reverse("schedule"), {"day": "2026-12-10"})
        self.assertEqual(response.context["slots"], [slot])
        self.assertContains(response, "00:30–01:30")
