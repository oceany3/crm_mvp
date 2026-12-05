from django.contrib.auth import SESSION_KEY
from django.test import Client as Browser, TestCase
from django.urls import reverse

from .accounts import create_account
from .models import Account, Client, Instructor


class ContactEditingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = Account.objects.create(full_name="Анна Соколова", phone="+79001112000", role="admin")
        cls.customer = create_account("Дарья Лебедева", "+79001112001", "client")
        cls.trainer = create_account("Илья Орлов", "+79001112002", "instructor")

    def assert_login(self, role, name, phone, *, works):
        browser = Browser()
        browser.post(reverse("login"), {"role": role, "full_name": name, "phone": phone})
        self.assertEqual(SESSION_KEY in browser.session, works)

    def test_self_edit_updates_search_login_and_audit(self):
        self.client.force_login(self.customer)
        url = reverse("edit_my_profile")
        self.assertContains(self.client.get(reverse("client_profile")), url)
        response = self.client.post(url, {"full_name": "Волкова Марина", "phone": "8 (999) 111-22-33"})
        self.assertRedirects(response, reverse("client_profile"))
        profile = Client.objects.get(account=self.customer)
        self.assertEqual((profile.name_for_search, profile.phone), ("волкова марина", "+79991112233"))
        self.assertEqual(profile.card_changes.get().actor_id, self.customer.pk)
        self.assert_login("client", self.customer.full_name, self.customer.phone, works=False)
        self.assert_login("client", self.customer.full_name, profile.phone, works=False)
        self.assert_login("client", profile.full_name, self.customer.phone, works=False)
        self.assert_login("client", profile.full_name, profile.phone, works=True)

    def test_admin_edits_instructor_and_both_profiles_of_a_former_client(self):
        self.client.force_login(self.admin)
        previous = Client.objects.create(full_name=self.trainer.full_name, phone=self.trainer.phone, account=self.trainer)
        trainer = self.trainer.instructor_profile
        url = reverse("edit_instructor_contacts", args=[trainer.pk])
        self.assertContains(self.client.get(reverse("users")), url)
        response = self.client.post(url, {"full_name": "Орлов Алексей", "phone": "+79992221133"})
        self.assertRedirects(response, reverse("users"))
        for obj in [trainer, self.trainer, previous]:
            obj.refresh_from_db()
            self.assertEqual((obj.full_name, obj.phone), ("Орлов Алексей", "+79992221133"))
        self.assertEqual(previous.card_changes.get().actor_id, self.admin.pk)
        self.assert_login("instructor", "Илья Орлов", "+79001112002", works=False)
        self.assert_login("instructor", "Орлов Алексей", "+79992221133", works=True)

    def test_surname_order_and_registration_after_edit(self):
        self.assert_login("instructor", "Орлов Илья", self.trainer.phone, works=True)
        original_profile = self.customer.client_profile
        self.client.force_login(self.customer)
        self.client.post(reverse("edit_my_profile"), {"full_name": "Волкова Марина", "phone": "+79992221133"})
        self.client.logout()
        self.client.post(reverse("register"), {"full_name": self.customer.full_name, "phone": self.customer.phone})
        new_account = Account.objects.get(phone=self.customer.phone)
        self.assertNotEqual(new_account.pk, self.customer.pk)
        self.assertNotEqual(new_account.client_profile.pk, original_profile.pk)
        self.assert_login("client", self.customer.full_name, "+79992221133", works=False)
        self.assert_login("client", "Марина Волкова", "+79992221133", works=True)

    def test_unlinked_cards_can_be_edited_and_signed_in(self):
        self.client.force_login(self.admin)
        for model, role, route, phone in [
            (Client, "client", "edit_client_contacts", "+79992220001"),
            (Instructor, "instructor", "edit_instructor_contacts", "+79992220002"),
        ]:
            with self.subTest(role=role):
                record = model.objects.create(full_name="Ольга Тестова", phone=phone)
                if model is Instructor:
                    self.assertContains(self.client.get(reverse("users")), reverse(route, args=[record.pk]))
                self.client.post(reverse(route, args=[record.pk]), {"phone": phone, "full_name": "Тестова Вера"})
                record.refresh_from_db()
                self.assertEqual(record.account.role, role)
                self.assert_login(role, "Тестова Вера", phone, works=True)
                self.assert_login(role, "Ольга Тестова", phone, works=False)

    def test_permissions_conflicts_and_original_access_survive_failed_edit(self):
        self.client.force_login(self.customer)
        other_card = Client.objects.create(full_name="Павлов Иван", phone="+79992221155")
        for used_phone in [other_card.phone, self.trainer.phone, self.admin.phone]:
            response = self.client.post(reverse("edit_my_profile"), {"full_name": "Волкова Вера", "phone": used_phone})
            self.assertFormError(response.context["form"], "phone", "Этот телефон уже используется другой карточкой или учётной записью.")
        admin_routes = [
            reverse("edit_instructor_contacts", args=[self.trainer.instructor_profile.pk]),
            reverse("edit_client_contacts", args=[other_card.pk]),
        ]
        for route in admin_routes:
            self.assertEqual(self.client.post(route, {"full_name": "Волкова Вера", "phone": self.customer.phone}).status_code, 403)
        self.assertFalse(self.customer.client_profile.card_changes.exists())
        self.assert_login("client", self.customer.full_name, self.customer.phone, works=True)
        self.client.force_login(self.trainer)
        self.assertEqual(self.client.get(reverse("edit_my_profile")).status_code, 403)

    def test_old_patronymics_supported_in_both_orders_without_exposing_them(self):
        self.client.force_login(self.admin)
        for full_name, public_name, phone in [
            ("Александра Константиновна Воронцова", "Александра Воронцова", "+79990001001"),
            ("Петров Иван Сергеевич", "Петров Иван", "+79990001002"),
        ]:
            account = Account.objects.create(full_name=full_name, phone=phone, role="client")
            profile = Client.objects.create(full_name=full_name, phone=phone, account=account)
            self.assert_login("client", public_name, phone, works=True)
            response = self.client.get(reverse("clients"), {"q": public_name})
            self.assertContains(response, public_name)
            self.assertNotContains(response, full_name)
            response = self.client.get(reverse("edit_client_contacts", args=[profile.pk]))
            self.assertContains(response, public_name)
            self.assertNotContains(response, full_name)

    def test_editing_disabled_account_keeps_it_disabled(self):
        self.trainer.is_active = False
        self.trainer.save(update_fields=["is_active"])
        self.client.force_login(self.admin)
        url = reverse("edit_instructor_contacts", args=[self.trainer.instructor_profile.pk])
        self.assertRedirects(self.client.post(url, {
            "full_name": "Орлов Алексей", "phone": self.trainer.phone,
        }), reverse("users"))
        self.trainer.refresh_from_db()
        self.assertFalse(self.trainer.is_active)
        self.assert_login("instructor", "Орлов Алексей", self.trainer.phone, works=False)

    def test_source_can_be_added_later_by_admin(self):
        self.client.force_login(self.admin)
        self.assertNotContains(self.client.get(reverse("new_client")), 'name="source"')
        profile = self.customer.client_profile
        response = self.client.post(reverse("edit_client_notes", args=[profile.pk]), {"source": "Рекомендация"})
        self.assertRedirects(response, reverse("client_card", args=[profile.pk]))
        self.assertContains(self.client.get(reverse("client_card", args=[profile.pk])), "Рекомендация")
