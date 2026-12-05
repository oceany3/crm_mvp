from datetime import datetime, time, timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import Client as Browser, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import demo_data
from .models import Account, Booking, BookingChange, Client, Instructor, Slot
from .scheduling import slot_version


def upcoming_morning():
    day = timezone.localdate() + timedelta(days=2)
    return timezone.make_aware(datetime.combine(day, time(11)))


class PhoneBookingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = Account.objects.create(
            full_name="Анна Тестова", phone="+70000000101", role=Account.Role.ADMIN,
        )
        cls.customer = Client.objects.create(full_name="Мария Тестова", phone="+70000000102")
        cls.instructor = Instructor.objects.create(full_name="Илья Тестов")
        starts_at = upcoming_morning()
        cls.slot = Slot.objects.create(
            instructor=cls.instructor, starts_at=starts_at, duration_minutes=60,
            service="Индивидуальное занятие",
        )
        cls.other_slot = Slot.objects.create(
            instructor=cls.instructor, starts_at=starts_at + timedelta(hours=1),
            duration_minutes=60, service=cls.slot.service,
        )

    def log_in(self, browser=None):
        browser = browser or self.client
        return browser.post(reverse("login"), {
            "role": Account.Role.ADMIN, "full_name": "анна  тестова", "phone": "+7 (000) 000-01-01",
        })

    def confirm_url(self, customer=None, slot=None):
        return reverse("confirm_booking", args=[(customer or self.customer).pk, (slot or self.slot).pk])

    def test_login_and_search_by_russian_name_or_normalized_phone(self):
        rejected = self.client.post(reverse("login"), {"full_name": "Ошибочное имя", "phone": self.admin.phone})
        self.assertContains(rejected, "Проверьте фамилию, имя и телефон.")
        self.assertRedirects(self.log_in(), reverse("schedule"))
        for query in ["мария", "8 (000) 000-01-02"]:
            response = self.client.get(reverse("clients"), {"q": query})
            self.assertContains(response, self.customer.full_name)
        self.assertRedirects(self.client.post(reverse("logout")), reverse("login"))
        self.assertEqual(self.client.get(reverse("clients")).status_code, 302)

    def test_existing_client_booking_is_visible_in_card_and_calendar(self):
        self.log_in()
        schedule_url = reverse("booking_schedule", args=[self.customer.pk])
        day = timezone.localdate(self.slot.starts_at)
        response = self.client.get(schedule_url, {"day": day, "instructor": self.instructor.pk})
        self.assertContains(response, "Свободен", count=2)
        self.assertContains(response, "11:00–12:00")
        self.assertContains(response, self.instructor.full_name)
        self.assertContains(self.client.get(schedule_url, {"day": day + timedelta(days=1)}), "Слоты по выбранным условиям не найдены.")
        self.assertContains(self.client.get(self.confirm_url()), "Подтвердить запись")
        self.assertFalse(Booking.objects.exists())

        response = self.client.post(self.confirm_url(), {"slot_version": slot_version(self.slot)}, follow=True)
        self.assertContains(response, "Запись на занятие подтверждена.")
        self.assertContains(response, "Подтверждена")
        booking = Booking.objects.get()
        self.assertEqual((booking.client, booking.slot, booking.created_by), (self.customer, self.slot, self.admin))
        self.assertContains(self.client.get(reverse("schedule")), "Занят")

    def test_new_client_can_be_booked_with_optional_equipment_comment(self):
        self.log_in()
        response = self.client.get(reverse("clients"), {"q": "0000000103"})
        self.assertContains(response, "Клиенты по этому запросу не найдены.")
        response = self.client.post(reverse("new_client"), {
            "full_name": "Олег Тестов", "phone": "+7 000 000-01-03", "source": "Звонок",
            "equipment_note": "Рост 170 см", "comment": "Размер уточнить на месте",
        }, follow=True)
        self.assertContains(response, "Карточка клиента создана.")
        self.assertContains(response, "Рост 170 см")
        self.assertContains(response, "Размер уточнить на месте")
        self.assertNotContains(response, "Звонок")
        customer = Client.objects.get(phone="+70000000103")
        response = self.client.post(self.confirm_url(customer), {"slot_version": slot_version(self.slot)}, follow=True)
        self.assertContains(response, "Подтверждена")
        self.assertEqual(Booking.objects.get().client, customer)

    def test_invalid_phone_keeps_name_and_duplicate_offers_existing_card(self):
        self.log_in()
        response = self.client.post(reverse("new_client"), {"full_name": "Олег Тестов", "phone": "123"})
        self.assertContains(response, "Введите телефон в формате +7 (919) 123-45-67.")
        self.assertContains(response, 'value="Олег Тестов"')
        response = self.client.post(reverse("new_client"), {
            "full_name": "Олег Тестов", "phone": "8 (000) 000-01-02",
        })
        self.assertContains(response, "Карточка с таким телефоном уже существует.")
        self.assertContains(response, reverse("client_card", args=[self.customer.pk]))
        self.assertEqual(Client.objects.count(), 1)

    def test_stale_confirmation_offers_another_slot_and_db_enforces_uniqueness(self):
        self.log_in()
        other = Browser()
        self.log_in(other)
        entered = other.get(self.confirm_url())
        self.assertContains(entered, "Подтвердить запись")
        data = {"slot_version": entered.context["slot_version"]}
        self.client.post(self.confirm_url(), data)
        response = other.post(self.confirm_url(), data, follow=True)
        self.assertContains(response, "Слот уже недоступен. Выберите другое время.")
        self.assertContains(response, self.confirm_url(slot=self.other_slot))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Booking.objects.create(client=self.customer, slot=self.slot, created_by=self.admin)
        self.assertEqual(Booking.objects.count(), 1)

    def test_blocked_slot_cannot_be_booked_directly(self):
        self.log_in()
        Slot.objects.filter(pk=self.slot.pk).update(blocked=True)
        response = self.client.post(self.confirm_url(), follow=True)
        self.assertContains(response, "Недоступен")
        self.assertNotContains(response, self.confirm_url())
        self.assertFalse(Booking.objects.exists())

    def test_server_requires_administrator_and_csrf_for_writes(self):
        self.assertEqual(self.client.post(reverse("new_client")).status_code, 302)
        self.assertEqual(self.client.post(self.confirm_url()).status_code, 302)
        for index, role in enumerate([Account.Role.CLIENT, Account.Role.INSTRUCTOR], start=1):
            account = Account.objects.create(full_name="Тест прав", phone=f"+7000000020{index}", role=role)
            self.client.force_login(account)
            self.assertEqual(self.client.get(reverse("clients")).status_code, 403)
            self.assertEqual(self.client.post(reverse("new_client")).status_code, 403)
            self.assertEqual(self.client.post(self.confirm_url()).status_code, 403)
        browser = Browser(enforce_csrf_checks=True)
        browser.force_login(self.admin)
        self.assertEqual(browser.post(self.confirm_url()).status_code, 403)
        self.assertFalse(Booking.objects.exists())


class DemoDataTests(TestCase):
    def test_repeated_seed_keeps_edits_and_bookings(self):
        call_command("seed_demo", stdout=StringIO())
        client = Client.objects.get(phone="+70000000002")
        client.full_name = "Изменённое имя"
        client.phone = "+70000000899"
        client.save()
        seeded_ids = set(Booking.objects.values_list("pk", flat=True))
        instructor = Instructor.objects.get(phone="+70000000005")
        booking = Booking.objects.create(
            client=client, slot=Slot.objects.filter(instructor=instructor).earliest("starts_at"), created_by=Account.objects.get(role=Account.Role.ADMIN),
        )
        self.assertEqual(instructor.account.role, Account.Role.INSTRUCTOR)
        self.assertEqual(instructor.phone, instructor.account.phone)
        Account.objects.filter(pk=instructor.account_id).update(is_active=False)

        with patch.object(demo_data, "CLIENT", {"full_name": "Новое имя в примерах", "phone": "+70000000768"}):
            call_command("seed_demo", stdout=StringIO())
        client.refresh_from_db()
        self.assertEqual(client.full_name, "Изменённое имя")
        self.assertEqual(client.phone, "+70000000899")
        self.assertEqual(Client.objects.count(), 2)
        self.assertEqual(Slot.objects.count(), len(demo_data.SLOTS))
        self.assertSetEqual(set(Booking.objects.values_list("pk", flat=True)), seeded_ids | {booking.pk})
        self.assertEqual(Account.objects.filter(role=Account.Role.INSTRUCTOR).count(), 1 + len(demo_data.EXTRA_INSTRUCTORS))
        self.assertFalse(Account.objects.get(pk=instructor.account_id).is_active)


@override_settings(CRM_BREAK_MINUTES=30)
class ScheduleAndRolesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = Account.objects.create(
            full_name="Анна Тестова", phone="+70000000200", role=Account.Role.ADMIN,
        )
        cls.customer = Client.objects.create(
            full_name="Мария Тестова", phone="+70000000201",
            equipment_note="Рост 170 см", comment="Внутренний комментарий",
        )
        cls.instructor = Instructor.objects.create(full_name="Илья Тестов", phone="+70000000202")
        cls.other_instructor = Instructor.objects.create(full_name="Ольга Тестова", phone="+70000000203")

    def setUp(self):
        self.client.force_login(self.admin)

    def create_account(self, full_name, phone, role, **kwargs):
        return self.client.post(reverse("new_user"), {
            "full_name": full_name, "phone": phone, "role": role,
        }, **kwargs)

    def create_slot(self, time, instructor=None, **kwargs):
        return self.client.post(reverse("new_slot"), self.slot_fields(time, instructor), **kwargs)

    def slot_fields(self, time, instructor=None):
        return {
            "instructor": (instructor or self.instructor).pk, "day": upcoming_morning().date(), "start_time": time,
            "duration_minutes": 60, "service": Slot.Service.SKI,
        }

    def test_create_and_edit_slots_rejects_overlap_and_updates_booking_calendar(self):
        self.assertRedirects(self.create_slot("11:00"), reverse("schedule"))
        self.assertContains(self.create_slot("10:50"), "Слот пересекается с другим слотом инструктора.")
        self.assertRedirects(self.create_slot("11:00", self.other_instructor), reverse("schedule"))
        slot = Slot.objects.get(instructor=self.instructor)
        edit_url = reverse("edit_slot", args=[slot.pk])
        initial = self.client.get(edit_url)
        self.assertContains(initial, 'value="11:00"')
        data = dict(self.slot_fields("11:20"), slot_version=initial.context["form"]["slot_version"].value())
        self.assertRedirects(self.client.post(edit_url, data), reverse("schedule"))

        schedule = reverse("booking_schedule", args=[self.customer.pk])
        self.assertContains(self.client.get(schedule), "11:20–12:20")
        self.assertContains(self.client.get(schedule), reverse("confirm_booking", args=[self.customer.pk, slot.pk]))
        self.assertContains(self.client.post(edit_url, data, follow=True), "Слот уже изменён.")
        self.assertEqual(Slot.objects.count(), 2)

    def test_slot_service_must_be_one_of_the_three_disciplines(self):
        url = reverse("new_slot")
        form = self.client.get(url).context["form"]
        self.assertEqual([value for value, label in form.fields["service"].choices if value], Slot.Service.values)
        response = self.client.post(url, dict(self.slot_fields("11:00"), service="Другая услуга"))
        self.assertIn("service", response.context["form"].errors)
        self.assertFalse(Slot.objects.exists())

    def test_rest_rejects_29_and_accepts_30_minutes(self):
        self.create_slot("09:00")
        self.create_slot("10:00")
        response = self.create_slot("11:29")
        self.assertContains(response, "После двух занятий нужен перерыв не менее 30 мин.")
        self.assertContains(response, 'value="11:29"')
        self.assertRedirects(self.create_slot("11:30"), reverse("schedule"))
        self.assertEqual(Slot.objects.count(), 3)

    @override_settings(CRM_BREAK_MINUTES=45)
    def test_configured_break_and_blocked_slot(self):
        self.create_slot("09:00")
        self.create_slot("10:00")
        data = dict(self.slot_fields("11:15"), duration_minutes=15, blocked="on")
        self.assertRedirects(self.client.post(reverse("new_slot"), data), reverse("schedule"))
        self.assertContains(self.create_slot("11:44"), "После двух занятий нужен перерыв не менее 45 мин.")
        self.assertRedirects(self.create_slot("11:45"), reverse("schedule"))
        self.assertContains(self.client.get(reverse("schedule")), "Недоступен")

    def test_changed_slot_requires_new_confirmation_and_booked_slot_cannot_be_edited(self):
        self.create_slot("11:00")
        slot = Slot.objects.get()
        booking_url = reverse("confirm_booking", args=[self.customer.pk, slot.pk])
        edit_url = reverse("edit_slot", args=[slot.pk])
        old_version = self.client.get(booking_url).context["slot_version"]
        self.client.post(edit_url, dict(self.slot_fields("12:00"), slot_version=old_version))

        response = self.client.post(booking_url, {"slot_version": old_version}, follow=True)
        self.assertContains(response, "Расписание изменилось.")
        self.assertFalse(Booking.objects.exists())
        version = self.client.get(booking_url).context["slot_version"]
        self.client.post(booking_url, {"slot_version": version})
        response = self.client.post(edit_url, dict(self.slot_fields("13:00"), slot_version=version), follow=True)
        self.assertContains(response, "Занятый слот нельзя изменить.")
        self.assertEqual(timezone.localtime(Booking.objects.get().slot.starts_at).hour, 12)

    def test_admin_creates_instructor_and_links_or_creates_client_by_phone(self):
        response = self.create_account("Никита Тестов", "+7 000 000-02-04", Account.Role.INSTRUCTOR, follow=True)
        self.assertContains(response, "Учётная запись создана.")
        new_instructor = Instructor.objects.get(full_name="Никита Тестов")
        self.assertEqual(new_instructor.account.phone, new_instructor.phone)
        self.assertRedirects(self.create_account("Мария Тестова", self.customer.phone, Account.Role.CLIENT), reverse("users"))
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.account.role, Account.Role.CLIENT)
        self.assertEqual(self.customer.equipment_note, "Рост 170 см")
        self.assertEqual(Client.objects.count(), 1)
        self.create_account("Гость Тестов", "+70000000205", Account.Role.CLIENT)
        self.assertIsNotNone(Client.objects.get(phone="+70000000205").account)

        duplicate = self.create_account("Никита Другой", "8 (000) 000-02-04", Account.Role.CLIENT)
        self.assertContains(duplicate, "Учётная запись с таким телефоном уже существует.")
        self.assertContains(duplicate, reverse("edit_user_access", args=[new_instructor.account_id]))
        self.create_account("Другой администратор", "+70000000206", Account.Role.ADMIN)
        self.assertFalse(Account.objects.filter(phone="+70000000206").exists())

    def test_instructor_login_and_schedule_are_scoped_to_linked_profile(self):
        self.create_account(self.instructor.full_name, self.instructor.phone, Account.Role.INSTRUCTOR)
        self.create_slot("11:00")
        self.create_slot("13:00", self.other_instructor)
        own_slot = Slot.objects.get(instructor=self.instructor)
        other_slot = Slot.objects.get(instructor=self.other_instructor)
        other_client = Client.objects.create(
            full_name="Сергей Тестов", phone="+70000000207", equipment_note="Чужая заметка",
        )
        for customer, slot in [(self.customer, own_slot), (other_client, other_slot)]:
            Booking.objects.create(client=customer, slot=slot, created_by=self.admin)

        browser = Browser()
        response = browser.post(reverse("login"), {
            "role": Account.Role.INSTRUCTOR, "full_name": self.instructor.full_name, "phone": self.instructor.phone,
        })
        self.assertRedirects(response, reverse("my_schedule"))
        own = browser.get(reverse("my_schedule"), {"instructor": self.other_instructor.pk})
        self.assertContains(own, self.customer.full_name)
        self.assertContains(own, "Рост 170 см")
        for forbidden in (self.customer.phone, "Внутренний комментарий", "Чужая заметка", "13:00–14:00"):
            self.assertNotContains(own, forbidden)
        self.assertEqual(browser.get(reverse("client_card", args=[self.customer.pk])).status_code, 403)
        self.assertEqual(browser.get(reverse("users")).status_code, 403)
        self.assertEqual(browser.post(reverse("new_slot"), self.slot_fields("15:00")).status_code, 403)

    def test_role_change_and_deactivation_remove_existing_access_without_erasing_schedule(self):
        self.create_account(self.instructor.full_name, self.instructor.phone, Account.Role.INSTRUCTOR)
        self.create_slot("11:00")
        account = Account.objects.get(phone=self.instructor.phone)
        access_url = reverse("edit_user_access", args=[account.pk])
        self.assertEqual(self.client.post(reverse("edit_user_access", args=[self.admin.pk])).status_code, 404)
        browser = Browser()
        browser.force_login(account)
        self.assertEqual(browser.get(reverse("my_schedule")).status_code, 200)

        self.assertRedirects(self.client.post(access_url, {"role": Account.Role.CLIENT, "is_active": "on"}), reverse("users"))
        self.assertEqual(browser.get(reverse("my_schedule")).status_code, 403)
        self.assertEqual(Client.objects.get(account=account).phone, self.instructor.phone)
        self.assertRedirects(self.client.post(access_url, {"role": Account.Role.INSTRUCTOR}), reverse("users"))
        self.assertEqual(browser.get(reverse("my_schedule")).status_code, 302)
        self.assertContains(browser.post(reverse("login"), {
            "full_name": self.instructor.full_name, "phone": self.instructor.phone,
        }), "Проверьте фамилию, имя и телефон.")
        self.assertEqual(Slot.objects.get().instructor, self.instructor)


@override_settings(CRM_HOLD_MINUTES=10, CRM_BREAK_MINUTES=30)
class PortalAndBookingChangesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = Account.objects.create(full_name="Администратор Тест", phone="+70000000300", role=Account.Role.ADMIN)
        cls.customer = Client.objects.create(full_name="Дарья Тестова", phone="+70000000301", comment="Внутренний комментарий")
        cls.instructor = Instructor.objects.create(full_name="Кирилл Тестов")
        cls.slot = Slot.objects.create(
            starts_at=upcoming_morning(), duration_minutes=60,
            service="Индивидуальное занятие", instructor=cls.instructor,
        )
        cls.target = Slot.objects.create(
            starts_at=cls.slot.ends_at, duration_minutes=60,
            service=cls.slot.service, instructor=cls.instructor,
        )

    def register(self, browser=None, **overrides):
        browser = browser or self.client
        data = {"full_name": self.customer.full_name, "phone": self.customer.phone}
        return browser.post(reverse("register"), dict(data, **overrides))

    def reserve(self, browser=None, slot=None, **kwargs):
        slot = slot or self.slot
        browser = browser or self.client
        url = reverse("reserve", args=[slot.pk])
        return browser.post(url, {"slot_version": slot.version}, **kwargs)

    def existing_booking(self):
        return Booking.objects.create(client=self.customer, slot=self.slot, created_by=self.admin)

    def test_registration_links_matching_card_without_increasing_privileges(self):
        wrong = self.register(full_name="Другое имя")
        self.assertContains(wrong, "Проверьте имя и телефон клиента")
        self.assertEqual(Account.objects.count(), 1)
        self.assertRedirects(self.register(role="admin"), reverse("portal_calendar"))
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.account.role, Account.Role.CLIENT)
        self.assertEqual(self.customer.comment, "Внутренний комментарий")
        self.assertEqual(Client.objects.count(), 1)
        self.assertEqual(self.client.get(reverse("users")).status_code, 403)
        duplicate = self.register(Browser(), phone="8 (000) 000-03-01")
        self.assertContains(duplicate, "Учётная запись с таким телефоном уже существует.")

    def test_new_registration_creates_card_and_existing_client_can_sign_in(self):
        name, phone = "Новый Клиент", "+70000000302"
        self.assertRedirects(self.register(full_name=name, phone=phone), reverse("portal_calendar"))
        account = Account.objects.get(phone=phone)
        self.assertEqual(Client.objects.get(phone=phone).account_id, account.pk)
        self.assertRedirects(
            Browser().post(reverse("login"), {"full_name": name, "phone": phone}), reverse("portal_calendar"),
        )

    def test_profile_shows_only_the_signed_in_clients_contact_details(self):
        profile_url = reverse("client_profile")
        self.assertRedirects(self.client.get(profile_url), f"{reverse('login')}?next={profile_url}")
        self.register()
        profile = self.client.get(profile_url)
        phone = "+7 (000) 000-03-01"
        self.assertContains(profile, self.customer.full_name)
        self.assertContains(profile, phone)
        self.assertNotContains(profile, self.customer.comment)
        other = Browser()
        self.register(other, full_name="Другой Клиент", phone="+70000000302")
        self.assertNotContains(other.get(profile_url, {"client": self.customer.pk}), phone)
        for route in ("portal", "portal_calendar"):
            self.assertNotContains(self.client.get(reverse(route)), phone)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(profile_url).status_code, 403)

    def test_root_and_login_open_the_calendar_for_the_selected_role(self):
        home, entrance = reverse("home"), reverse("login")
        self.assertRedirects(self.client.get(home), entrance)
        self.assertEqual(self.client.get(entrance).context["login_role"], Account.Role.CLIENT)
        self.register()
        self.assertRedirects(self.client.get(home), reverse("portal_calendar"))
        self.client.logout()
        for person, role, wrong_page, calendar in (
            (self.customer, Account.Role.CLIENT, "clients", "portal_calendar"),
            (self.admin, Account.Role.ADMIN, "client_profile", "schedule"),
        ):
            browser = Browser()
            response = browser.post(entrance, {
                "full_name": person.full_name, "phone": person.phone, "role": role, "next": reverse(wrong_page),
            })
            self.assertRedirects(response, reverse(calendar))
            self.assertRedirects(browser.get(home), reverse(calendar))
            self.assertEqual(browser.get(reverse(wrong_page)).status_code, 403)

    def test_next_lesson_follows_confirmed_upcoming_bookings(self):
        self.register()
        first = self.existing_booking()
        later = Booking.objects.create(client=self.customer, slot=self.target, created_by=self.admin)
        before = self.slot.starts_at - timedelta(minutes=10)
        with patch("crm.booking_views.timezone.now", return_value=before):
            self.assertEqual(self.client.get(reverse("portal")).context["next_lesson"], first)
            first.status = Booking.Status.CANCELLED
            first.save(update_fields=["status"])
            self.assertEqual(self.client.get(reverse("portal")).context["next_lesson"], later)
        with patch("crm.booking_views.timezone.now", return_value=self.target.ends_at):
            self.assertIsNone(self.client.get(reverse("portal")).context["next_lesson"])

    def test_reservation_blocks_both_roles_and_only_owner_can_confirm(self):
        self.register()
        self.assertContains(self.client.get(reverse("portal_calendar")), "Кирилл Тестов")
        response = self.reserve(follow=True)
        self.assertContains(response, "Подтвердите запись.")
        self.assertNotContains(response, "по московскому времени")
        hold = Booking.objects.get()
        hold_url = reverse("confirm_hold", args=[hold.pk])
        self.assertAlmostEqual(hold.expires_at - hold.created_at, timedelta(minutes=10), delta=timedelta(seconds=1))
        other = Browser()
        self.register(other, full_name="Другой Клиент", phone="+70000000302")
        self.assertContains(self.reserve(other, follow=True), "Слот уже недоступен.")
        self.assertContains(other.post(hold_url, follow=True), "Резерв больше не действует.")
        admin = Browser()
        admin.force_login(self.admin)
        reserve_url = reverse("confirm_booking", args=[self.customer.pk, self.slot.pk])
        self.assertContains(admin.post(reserve_url, {"slot_version": self.slot.version}, follow=True), "Слот уже недоступен.")
        self.assertContains(admin.get(reverse("edit_slot", args=[self.slot.pk]), follow=True), "Слот в резерве")
        self.assertContains(self.client.post(hold_url, follow=True), "Запись на занятие подтверждена.")
        self.assertEqual(self.client.post(hold_url).status_code, 302)
        hold.refresh_from_db()
        self.assertEqual(hold.status, Booking.Status.CONFIRMED)
        self.assertIsNone(hold.expires_at)
        self.assertEqual(Booking.objects.count(), 1)

    def test_booking_closes_at_the_start_for_both_roles_and_transfers(self):
        self.register()
        admin = Browser()
        admin.force_login(self.admin)
        source = Booking.objects.create(client=self.customer, slot=self.target, created_by=self.admin)
        day = {"day": timezone.localdate(self.slot.starts_at)}
        reserve_url = reverse("reserve", args=[self.slot.pk])
        admin_url = reverse("confirm_booking", args=[self.customer.pk, self.slot.pk])
        move_url = reverse("confirm_transfer", args=[source.pk, self.slot.pk])
        data = {"slot_version": self.slot.version, "reason": "Проверка времени"}
        with patch("django.utils.timezone.now", return_value=self.slot.starts_at - timedelta(seconds=1)):
            self.assertContains(admin.get(admin_url), "Подтвердить запись")
            self.assertContains(self.client.get(move_url), "Подтвердить перенос")
        for moment in (self.slot.starts_at, self.slot.ends_at + timedelta(days=1)):
            with self.subTest(moment=moment), patch("django.utils.timezone.now", return_value=moment):
                calendar = self.client.get(reverse("portal_calendar"), day)
                self.assertContains(calendar, "Запись закрыта")
                self.assertContains(calendar, "свободных мест 0")
                self.assertNotContains(calendar, reserve_url)
                admin_calendar = admin.get(reverse("booking_schedule", args=[self.customer.pk]), day)
                self.assertNotContains(admin_calendar, admin_url)
                self.assertContains(admin.get(admin_url, follow=True), "Слот уже недоступен.")
                self.assertContains(admin.post(admin_url, data, follow=True), "Слот уже недоступен.")
                self.assertContains(self.client.post(reserve_url, data, follow=True), "Слот уже недоступен.")
                for browser in (self.client, admin):
                    self.assertContains(browser.post(move_url, data), "Слот уже недоступен.")
                self.assertEqual(Booking.objects.count(), 1)
                source.refresh_from_db()
                self.assertEqual(source.status, Booking.Status.CONFIRMED)
                self.assertFalse(source.changes.exists())

    def test_reservation_expires_at_start_including_holds_from_older_versions(self):
        self.register()
        with patch("django.utils.timezone.now", return_value=self.slot.starts_at - timedelta(minutes=2)):
            self.reserve()
        hold = Booking.objects.get()
        self.assertEqual(hold.expires_at, self.slot.starts_at)
        hold_url = reverse("confirm_hold", args=[hold.pk])
        # Older versions could issue ten-minute holds even two minutes before start.
        Booking.objects.filter(pk=hold.pk).update(expires_at=self.slot.starts_at + timedelta(minutes=8))
        with patch("django.utils.timezone.now", return_value=self.slot.starts_at):
            self.assertNotContains(self.client.get(reverse("portal")), hold_url)
            self.assertContains(self.client.get(hold_url, follow=True), "Резерв больше не действует")
            self.assertContains(self.client.post(hold_url, follow=True), "Резерв больше не действует")
            self.assertFalse(Booking.objects.active_at(self.slot.starts_at).exists())
            admin = Browser()
            admin.force_login(self.admin)
            self.assertRedirects(admin.post(reverse("edit_slot", args=[self.slot.pk]), {
                "instructor": self.instructor.pk, "day": timezone.localdate(self.slot.starts_at) + timedelta(days=1),
                "start_time": "11:00", "duration_minutes": 60, "service": Slot.Service.SKI,
                "slot_version": self.slot.version,
            }), reverse("schedule"))
            self.slot.refresh_from_db()
            self.assertEqual(self.slot.availability, Slot.Availability.AVAILABLE)
            self.assertContains(self.client.post(hold_url, follow=True), "Резерв больше не действует")

    @override_settings(CRM_HOLD_MINUTES=1)
    def test_expiry_makes_slot_available_without_cleanup_job(self):
        self.register()
        self.reserve()
        hold = Booking.objects.get()
        other = Browser()
        self.register(other, full_name="Другой Клиент", phone="+70000000302")
        with patch("crm.booking_views.timezone.now", return_value=hold.expires_at):
            self.assertContains(other.get(reverse("portal_calendar")), "Свободен", count=2)
            expired = self.client.post(reverse("confirm_hold", args=[hold.pk]), follow=True)
            self.assertContains(expired, "Резерв больше не действует.")
            self.assertContains(self.reserve(other, follow=True), "Подтвердите запись.")
        self.assertEqual(Booking.objects.get().client.phone, "+70000000302")

    def test_client_transfer_creates_new_booking_and_cancellation_releases_slot(self):
        self.register()
        source = self.existing_booking()
        url = reverse("confirm_transfer", args=[source.pk, self.target.pk])
        self.assertContains(self.client.get(url), "12:00–13:00")
        self.assertContains(self.client.post(url, {
            "slot_version": self.target.version, "reason": "Удобнее позже", "comment": "Просьба клиента",
        }, follow=True), "Занятие перенесено.")
        source.refresh_from_db()
        self.assertEqual(source.status, Booking.Status.MOVED)
        self.assertEqual(self.slot.availability, Slot.Availability.AVAILABLE)
        change = source.changes.get()
        self.assertEqual(change.reason, "Удобнее позже")
        self.assertEqual(change.replacement.slot, self.target)
        cancellation = reverse("change_booking", args=[change.replacement_id, "cancel"])
        self.assertContains(self.client.post(cancellation, {"reason": "Изменились планы"}, follow=True), "Занятие отменено.")
        self.assertEqual(self.target.availability, Slot.Availability.AVAILABLE)
        self.assertContains(self.client.get(reverse("portal")), "Отменена")
        self.assertContains(self.reserve(slot=self.target, follow=True), "Подтвердить запись")

    def test_failed_transfer_leaves_original_booking_when_target_unavailable_or_write_fails(self):
        self.register()
        source = self.existing_booking()
        url = reverse("confirm_transfer", args=[source.pk, self.target.pk])
        data = {"slot_version": self.target.version, "reason": "Перенос"}
        with patch("crm.bookings.BookingChange.objects.create", side_effect=ValidationError("Запись не сохранена.")):
            self.assertContains(self.client.post(url, data), "Запись не сохранена.")
        self.assertEqual(Booking.objects.count(), 1)
        self.assertEqual(Booking.objects.get().status, Booking.Status.CONFIRMED)

        Booking.objects.create(slot=self.target, client=self.customer, created_by=self.admin)
        self.assertContains(self.client.post(url, data), "Слот уже недоступен.")
        source.refresh_from_db()
        self.assertEqual(source.status, Booking.Status.CONFIRMED)
        self.assertFalse(source.changes.exists())

    def test_transfer_rechecks_instructor_break_before_releasing_original_slot(self):
        self.register()
        source = self.existing_booking()
        unavailable = Slot.objects.create(
            instructor=self.instructor, starts_at=self.target.ends_at + timedelta(minutes=29), duration_minutes=60,
            service=self.target.service,
        )
        result = self.client.post(
            reverse("confirm_transfer", args=[source.pk, unavailable.pk]), {"slot_version": unavailable.version},
        )
        self.assertContains(result, "После двух занятий нужен перерыв")
        self.assertEqual(Booking.objects.get().status, Booking.Status.CONFIRMED)

    @override_settings(CRM_CANCEL_NOTICE_MINUTES=60)
    def test_admin_marks_attendance_and_cancellation_initiators_are_recorded(self):
        self.client.force_login(self.admin)
        booking = self.existing_booking()
        for action, message in [("late", "Опоздание отмечено."), ("no_show", "Неявка отмечена.")]:
            url = reverse("change_booking", args=[booking.pk, action])
            self.assertContains(self.client.post(url, {"comment": "Уточнение"}, follow=True), message)
        booking.refresh_from_db()
        self.assertEqual(booking.attendance, Booking.Attendance.NO_SHOW)
        self.assertEqual(booking.changes.count(), 2)
        self.assertEqual(self.slot.availability, Slot.Availability.BOOKED)

        with patch("crm.booking_views.timezone.now", return_value=self.slot.starts_at - timedelta(minutes=20)):
            self.client.post(reverse("change_booking", args=[booking.pk, "cancel"]), {"initiator": "park"})
            new = Booking.objects.create(client=self.customer, slot=self.target, created_by=self.admin)
        park = booking.changes.get(action=BookingChange.Action.CANCEL)
        self.assertEqual(park.initiator, BookingChange.Initiator.PARK)
        self.assertFalse(park.late_cancellation)
        with patch("crm.booking_views.timezone.now", return_value=self.target.starts_at - timedelta(minutes=20)):
            self.client.post(reverse("change_booking", args=[new.pk, "cancel"]), {"initiator": "client"})
        self.assertTrue(new.changes.get().late_cancellation)
        self.assertEqual(self.slot.availability, Slot.Availability.AVAILABLE)

    def test_history_keeps_original_time_when_released_slot_is_edited(self):
        self.client.force_login(self.admin)
        booking = self.existing_booking()
        self.client.post(reverse("change_booking", args=[booking.pk, "cancel"]), {"initiator": "park"})
        edit = reverse("edit_slot", args=[self.slot.pk])
        self.assertRedirects(self.client.post(edit, {
            "instructor": self.instructor.pk, "day": timezone.localdate(self.slot.starts_at) + timedelta(days=2), "start_time": "14:00",
            "duration_minutes": 30, "service": Slot.Service.SNOWBOARD, "slot_version": self.slot.version,
        }), reverse("schedule"))
        result = self.client.get(reverse("booking_detail", args=[booking.pk]))
        self.assertContains(result, "11:00–12:00")
        self.assertNotContains(result, Slot.Service.SNOWBOARD)

    def test_park_can_cancel_lesson_and_close_slot_in_same_operation(self):
        self.client.force_login(self.admin)
        booking = self.existing_booking()
        url = reverse("change_booking", args=[booking.pk, "cancel"])
        response = self.client.post(url, {"initiator": "client", "close_slot": "on"})
        self.assertContains(response, "Закрыть слот можно при отмене по инициативе парка")
        self.assertEqual(Booking.objects.get().status, Booking.Status.CONFIRMED)
        response = self.client.post(url, {"initiator": "park", "close_slot": "on"}, follow=True)
        self.assertContains(response, "Слот закрыт для записи.")
        self.slot.refresh_from_db()
        self.assertEqual(self.slot.availability, Slot.Availability.BLOCKED)

    def test_admin_can_add_equipment_notes_after_portal_registration(self):
        self.register()
        admin = Browser()
        admin.force_login(self.admin)
        url = reverse("edit_client_notes", args=[self.customer.pk])
        response = admin.post(url, {"equipment_note": "Размер обуви 39", "comment": "Уточнить на месте"}, follow=True)
        self.assertContains(response, "Заметки клиента сохранены.")
        self.assertContains(response, "Размер обуви 39")
        self.assertEqual(Client.objects.get().account.role, Account.Role.CLIENT)

    def test_customer_cannot_read_or_change_other_bookings_or_mark_attendance(self):
        self.register()
        booking = self.existing_booking()
        self.assertEqual(self.client.post(reverse("change_booking", args=[booking.pk, "late"])).status_code, 403)
        other = Browser()
        self.register(other, full_name="Другой Клиент", phone="+70000000302")
        self.assertEqual(other.get(reverse("booking_detail", args=[booking.pk])).status_code, 404)
        self.assertEqual(other.post(reverse("change_booking", args=[booking.pk, "cancel"])).status_code, 404)
        self.assertEqual(Booking.objects.get().status, Booking.Status.CONFIRMED)
