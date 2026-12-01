from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Account, Booking, BookingChange, Client, ClientCardChange, Instructor, Slot


class ClientCardHistoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = Account.objects.create(
            full_name="Анна Соколова", phone="+79000001001", role=Account.Role.ADMIN,
        )
        cls.record = Client.objects.create(
            full_name="Мария Волкова", phone="+79000001002",
            source="Звонок", equipment_note="Размер 37", comment="Уточнить время",
        )

    def setUp(self):
        self.client.force_login(self.admin)
        self.card_url = reverse("client_card", args=[self.record.pk])
        self.edit_url = reverse("edit_client_notes", args=[self.record.pk])

    def test_changes_show_old_and_new_values_and_preserve_bookings(self):
        instructor = Instructor.objects.create(full_name="Илья Орлов")
        slot = Slot.objects.create(
            instructor=instructor, starts_at=timezone.now() + timedelta(days=3),
            duration_minutes=60, service="Индивидуальное занятие",
        )
        booking = Booking.objects.create(
            client=self.record, slot=slot, created_by=self.admin, status=Booking.Status.CANCELLED,
        )
        cancellation = BookingChange.objects.create(
            booking=booking, actor=self.admin, action=BookingChange.Action.CANCEL, reason="По просьбе клиента",
        )

        first_edit = {"source": "Сайт", "equipment_note": "Размер 38", "comment": "Уточнить время"}
        self.assertRedirects(self.client.post(self.edit_url, first_edit), self.card_url)
        first = self.record.card_changes.get()
        self.assertEqual(first.actor, self.admin)
        self.assertEqual(first.changes, {
            "source": {"before": "Звонок", "after": "Сайт"},
            "equipment_note": {"before": "Размер 37", "after": "Размер 38"},
        })
        self.assertGreaterEqual(first.created_at, self.record.created_at)

        second_edit = {**first_edit, "equipment_note": ""}
        response = self.client.post(self.edit_url, second_edit, follow=True)
        self.assertContains(response, "История карточки")
        self.assertContains(response, "Карточка создана")
        self.assertContains(response, self.admin.full_name)
        self.assertContains(response, "Размер 37")
        self.assertContains(response, "Размер 38")
        self.assertContains(response, "Отменена")
        newest, earlier = self.record.card_changes.all()
        self.assertEqual(newest.changes, {"equipment_note": {"before": "Размер 38", "after": ""}})
        self.assertEqual(earlier.pk, first.pk)
        self.assertEqual(booking.changes.get().pk, cancellation.pk)

    def test_unchanged_or_invalid_form_does_not_write_history(self):
        unchanged = {
            "source": self.record.source, "equipment_note": self.record.equipment_note, "comment": self.record.comment,
        }
        self.assertRedirects(self.client.post(self.edit_url, unchanged), self.card_url)
        response = self.client.post(self.edit_url, {**unchanged, "source": "Сайт", "comment": "а" * 2001})
        self.assertEqual(response.status_code, 200)
        self.assertIn("comment", response.context["form"].errors)
        self.assertFalse(self.record.card_changes.exists())
        self.record.refresh_from_db()
        self.assertEqual(self.record.source, unchanged["source"])

    def test_browser_line_endings_do_not_create_an_edit(self):
        self.record.comment = "Позвонить утром\nУточнить время"
        self.record.save(update_fields=["comment"])
        payload = {
            "source": self.record.source, "equipment_note": self.record.equipment_note,
            "comment": self.record.comment.replace("\n", "\r\n"),
        }
        self.assertRedirects(self.client.post(self.edit_url, payload), self.card_url)
        self.assertFalse(self.record.card_changes.exists())
        self.record.refresh_from_db()
        self.assertEqual(self.record.comment, "Позвонить утром\nУточнить время")

    def test_edit_rolls_back_if_history_cannot_be_saved(self):
        with (
            patch("crm.views.ClientCardChange.objects.create", side_effect=RuntimeError("audit failure")),
            self.assertLogs("django.request", level="ERROR"),
            self.assertRaisesRegex(RuntimeError, "audit failure"),
        ):
            self.client.post(self.edit_url, {"source": "Сайт"})
        self.record.refresh_from_db()
        self.assertEqual(self.record.source, "Звонок")
        self.assertEqual(self.record.comment, "Уточнить время")
        self.assertFalse(ClientCardChange.objects.exists())

    def test_non_admin_cannot_view_or_edit_card_history(self):
        for index, role in enumerate((Account.Role.INSTRUCTOR, Account.Role.CLIENT), start=3):
            with self.subTest(role=role):
                account = Account.objects.create(full_name="Пётр Ветров", phone=f"+7900000100{index}", role=role)
                self.client.force_login(account)
                self.assertEqual(self.client.get(self.card_url).status_code, 403)
                self.assertEqual(self.client.post(self.edit_url, {"source": "Сайт"}).status_code, 403)
        self.assertFalse(ClientCardChange.objects.exists())
