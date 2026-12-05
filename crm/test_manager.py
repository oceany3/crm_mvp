from io import StringIO

from django.core.management import call_command
from django.test import Client as Browser, TestCase
from django.urls import reverse

from . import demo_data
from .models import Account, Booking, Client, Instructor


class ManagerWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", stdout=StringIO())
        cls.manager = Account.objects.get(role=Account.Role.MANAGER)
        cls.admin = Account.objects.get(role=Account.Role.ADMIN)
        cls.instructor = Instructor.objects.get(phone="+79000001011")
        cls.customer = Account.objects.create(full_name="Карпова Нина", role=Account.Role.CLIENT, phone="+79000008760")

    def test_seed_login_lands_on_analytics_and_reproduces_totals(self):
        login = reverse("login")
        self.assertContains(self.client.get(login), "Вход для клиента")
        self.assertContains(self.client.get(login, {"role": "manager"}), "Вход для управляющего")
        self.assertContains(self.client.post(login, {**demo_data.MANAGER, "role": "admin"}), "Выберите роль")
        result = self.client.post(login, {**demo_data.MANAGER, "role": "manager"}, follow=True)
        self.assertRedirects(result, reverse("analytics"))
        self.assertContains(result, reverse("staff_access"))
        self.assertRedirects(self.client.get(reverse("home")), reverse("analytics"))
        params = {"start": "2026-12-03", "end": "2026-12-03", "instructor": self.instructor.pk}
        report = self.client.get(reverse("analytics"), params)
        figures = report.context["slots"]
        self.assertEqual((figures.capacity, figures.booked, figures.load), (3, 2, 67))
        outcomes = self.client.get(reverse("analytics"), {**params, "chart": "outcomes"})
        self.assertEqual(outcomes.context["outcomes"], {"completed": 1, "no_show": 1, "cancelled": 1})
        for kind in ("days", "free"):
            self.assertContains(self.client.get(reverse("analytics"), {**params, "chart": kind}), "03.12.2026")
        empty = self.client.get(reverse("analytics"), {"start": "2000-01-01", "end": "2000-01-02", "chart": "outcomes"})
        self.assertContains(empty, "нет отмеченных результатов")

    def test_role_boundaries_for_reports(self):
        for account, allowed in ((self.manager, True), (self.admin, True), (self.instructor.account, False),
                                 (self.customer, False)):
            self.client.force_login(account)
            with self.subTest(role=account.role):
                page = self.client.get(reverse("analytics"))
                self.assertEqual(page.status_code, 200 if allowed else 403)
                if allowed:
                    options = dict(page.context["form"].fields["chart"].choices)
                    self.assertEqual("outcomes" in options, account == self.manager)
                outcomes = self.client.get(reverse("analytics"), {"chart": "outcomes"})
                self.assertEqual(outcomes.status_code, 200 if account == self.manager else 403)
                staff = self.client.get(reverse("staff_access"))
                self.assertEqual(staff.status_code, 200 if account == self.manager else 403)
        self.client.logout()
        self.assertRedirects(self.client.get(reverse("staff_access")), reverse("login") + "?next=/staff-access/")

    def test_staff_access_shows_only_staff_and_tracks_changes(self):
        Instructor.objects.create(full_name="Юдина Ольга")
        self.client.force_login(self.manager)
        staff_url = reverse("staff_access")
        page = self.client.get(staff_url)
        for text in (self.manager.full_name, self.admin.full_name, self.instructor.full_name, "Юдина Ольга",
                     "Разрешён", "Учётная запись не создана"):
            self.assertContains(page, text)
        for text in (self.customer.full_name, self.instructor.phone, self.admin.phone, "Изменить доступ"):
            self.assertNotContains(page, text)
        self.assertEqual(self.client.post(staff_url).status_code, 405)
        admin = Browser()
        admin.force_login(self.admin)
        target = reverse("edit_user_access", args=[self.instructor.account_id])
        self.assertRedirects(admin.post(target, {"role": "instructor"}), reverse("users"))
        self.assertContains(self.client.get(staff_url), "Отключён")

    def test_manager_cannot_open_or_change_operational_records(self):
        self.client.force_login(self.manager)
        booking = Booking.objects.filter(status=Booking.Status.CONFIRMED).first()
        for url in (reverse("clients"), reverse("schedule"), reverse("users"),
                    reverse("client_card", args=[booking.client_id]), reverse("booking_detail", args=[booking.pk])):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
        for url in (reverse("edit_user_access", args=[self.instructor.account_id]), reverse("new_user"),
                    reverse("edit_client_contacts", args=[booking.client_id]), reverse("edit_slot", args=[booking.slot_id]),
                    reverse("change_booking", args=[booking.pk, "cancel"]), reverse("complete_booking", args=[booking.pk])):
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url).status_code, 403)
        booking.refresh_from_db()
        self.assertEqual(booking.status, Booking.Status.CONFIRMED)

    def test_admin_can_assign_revoke_and_disable_manager_access(self):
        admin = Browser()
        admin.force_login(self.admin)
        data = {"full_name": "Синицын Павел", "phone": "+79000008767", "role": "manager"}
        self.assertRedirects(admin.post(reverse("new_user"), data), reverse("users"))
        account = Account.objects.get(phone=data["phone"])
        self.assertFalse(Client.objects.filter(account=account).exists())
        self.assertFalse(Instructor.objects.filter(account=account).exists())
        self.assertRedirects(self.client.post(reverse("login"), data), reverse("analytics"))
        access = reverse("edit_user_access", args=[account.pk])
        self.assertRedirects(admin.post(access, {"role": "instructor", "is_active": "on"}), reverse("users"))
        self.assertEqual(self.client.get(reverse("analytics")).status_code, 403)
        self.assertRedirects(admin.post(access, {"role": "manager", "is_active": "on"}), reverse("users"))
        self.assertEqual(self.client.get(reverse("analytics")).status_code, 200)
        self.assertRedirects(admin.post(access, {"role": "manager"}), reverse("users"))
        self.assertRedirects(self.client.get(reverse("analytics")), reverse("login") + "?next=/analytics/")
        self.assertContains(self.client.post(reverse("login"), data), "Проверьте фамилию")
