from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from .forms import AccountForm, ClientForm, FullNameField, PhoneField, RegistrationForm
from .identity import PHONE_ERROR, format_phone
from .models import Account


class IdentityValidationTests(SimpleTestCase):
    def test_russian_phone_formats_normalize_to_one_identity(self):
        field = PhoneField()
        for value in ("+7(919)123-45-67", "8 (919) 123-45-67", "79191234567", "9191234567"):
            with self.subTest(value=value):
                self.assertEqual(field.clean(value), "+79191234567")
                self.assertEqual(field.prepare_value(value), "+7 (919) 123-45-67")
        self.assertEqual(field.clean("+7 (000) 000-00-01"), "+70000000001")
        self.assertEqual(format_phone("+79191234567"), "+7 (919) 123-45-67")

    def test_unusable_phone_inputs_are_rejected(self):
        field = PhoneField()
        for value in ("+7 (919) 123-45", "+791912345678", "+14155552671", "+8 (919) 123-45-67",
                      "+7 ((919)) 123-45-67", "+7 919 123-4А-67", "+7 (000) 000-00-00"):
            with self.subTest(value=value), self.assertRaisesMessage(ValidationError, PHONE_ERROR):
                field.clean(value)

    def test_names_support_compound_parts_and_unicode_letters(self):
        field = FullNameField(minimum_parts=2)
        self.assertEqual(field.clean("  Анна-Мария   О’Нил "), "Анна-Мария О’Нил")
        self.assertEqual(field.clean("Иван Иванович Иванов"), "Иван Иванович Иванов")
        self.assertEqual(field.clean("Joa\u0303o da Silva"), "João da Silva")
        for value in ("Иван", "Иванов 123", "Анна_Мария Соколова", "Анна--Мария Соколова"):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                field.clean(value)

    def test_admin_forms_require_name_and_surname_while_self_registration_accepts_name(self):
        data = {"full_name": "Анна", "phone": "+79191234567", "role": "instructor"}
        with self.assertRaisesMessage(ValidationError, "Укажите имя и фамилию."):
            ClientForm().fields["full_name"].clean(data["full_name"])
        self.assertIn("full_name", AccountForm(data).errors)
        self.assertTrue(RegistrationForm(data).is_valid())


class IdentityLoginTests(TestCase):
    def test_existing_legacy_credentials_still_sign_in(self):
        account = Account.objects.create(
            full_name="Старый Администратор 2", phone="+14155552671", role=Account.Role.ADMIN,
        )
        response = self.client.post(
            reverse("login"), {"full_name": account.full_name, "phone": "+1 415 555 2671"},
        )
        self.assertRedirects(response, reverse("clients"))

    def test_invalid_login_reports_errors_for_both_identity_fields(self):
        response = self.client.post(reverse("login"), {"full_name": "111", "phone": "+791912345678"})
        self.assertFormError(response.context["form"], "phone", PHONE_ERROR)
        self.assertFormError(
            response.context["form"], "full_name", "В имени допустимы буквы, пробелы, дефисы и апострофы.",
        )
