from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Account, Booking, BookingChange, Client, Instructor, InstructorRequest, Slot


class InstructorWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = Account.objects.create(
            full_name="Анна Соколова", phone="+79000001001", role=Account.Role.ADMIN,
        )
        cls.instructor_account = Account.objects.create(
            full_name="Илья Орлов", phone="+79000001002", role=Account.Role.INSTRUCTOR,
        )
        cls.instructor = Instructor.objects.create(full_name=cls.instructor_account.full_name, account=cls.instructor_account)
        cls.customer_account = Account.objects.create(
            full_name="Мария Волкова", phone="+79000001003", role=Account.Role.CLIENT,
        )
        cls.customer = Client.objects.create(
            full_name=cls.customer_account.full_name, phone=cls.customer_account.phone, account=cls.customer_account,
        )
        cls.other_instructor = Instructor.objects.create(full_name="Алина Жукова")
        starts_at = timezone.now().replace(second=0, microsecond=0) + timedelta(days=10)
        cls.slot = Slot.objects.create(
            instructor=cls.instructor, starts_at=starts_at, duration_minutes=60, service=Slot.Service.SKI,
        )
        cls.other_slot = Slot.objects.create(
            instructor=cls.other_instructor, starts_at=starts_at, duration_minutes=60, service=cls.slot.service,
        )

    def request_url(self, slot=None):
        return reverse("new_instructor_request", kwargs={"slot_id": (slot or self.slot).pk})

    def submit_request(self, kind, note=""):
        return self.client.post(self.request_url(), {"kind": kind, "note": note, "slot_version": self.slot.version})

    def review_url(self, item):
        return reverse("admin_review_instructor_request", kwargs={"request_id": item.pk})

    def absence_request(self):
        self.client.force_login(self.instructor_account)
        self.assertRedirects(
            self.submit_request(InstructorRequest.Kind.ABSENCE, "Личное объяснение инструктору"),
            reverse("instructor_requests"),
        )
        self.client.force_login(self.admin)
        return InstructorRequest.objects.get()

    def test_instructor_login_own_request_and_admin_review(self):
        self.assertRedirects(self.client.post(reverse("login"), {
            "full_name": self.instructor_account.full_name, "phone": self.instructor_account.phone,
            "role": Account.Role.INSTRUCTOR,
        }), reverse("my_schedule"))
        self.assertEqual(self.client.get(self.request_url()).status_code, 200)
        self.assertEqual(self.client.get(self.request_url(self.other_slot)).status_code, 404)
        self.assertEqual(self.client.post(self.request_url(self.other_slot), {
            "kind": InstructorRequest.Kind.ABSENCE, "slot_version": self.other_slot.version,
        }).status_code, 404)
        self.assertEqual(self.client.get(reverse("admin_instructor_requests")).status_code, 403)

        missing_note = self.submit_request(InstructorRequest.Kind.ADJUSTMENT)
        self.assertContains(missing_note, "Укажите, какое изменение нужно внести.")
        self.assertFalse(InstructorRequest.objects.exists())
        for _ in range(2):
            self.assertRedirects(
                self.submit_request(InstructorRequest.Kind.ADJUSTMENT, "Могу начать на час позже"),
                reverse("instructor_requests"),
            )
        item = InstructorRequest.objects.get()
        self.assertContains(self.client.get(reverse("instructor_requests")), "Ожидает рассмотрения")
        self.assertEqual(self.client.post(self.review_url(item), {"action": "close"}).status_code, 403)

        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("admin_instructor_requests")), "Могу начать на час позже")
        page = self.client.get(self.review_url(item))
        self.assertContains(page, 'id="slot-editor"')
        self.assertNotContains(page, reverse("edit_slot", kwargs={"slot_id": self.slot.pk}))
        self.assertContains(self.client.post(self.review_url(item), {"action": "close"}), "Слот можно закрыть по запросу об отсутствии")
        resolved = self.client.post(self.review_url(item), {
            "action": "resolve", "response": "Время согласовано",
        })
        self.assertContains(resolved, "Запрос обработан.")
        self.assertContains(resolved, "Отметить необработанным")
        item.refresh_from_db()
        self.assertEqual(item.status, InstructorRequest.Status.RESOLVED)
        self.assertEqual(item.reviewed_by, self.admin)

        self.client.force_login(self.instructor_account)
        queue = self.client.get(reverse("instructor_requests"))
        self.assertContains(queue, "Обработан")
        self.assertContains(queue, "Время согласовано")

    def test_request_can_be_marked_pending_again_and_against_duplicate(self):
        item = self.absence_request()
        self.client.post(self.review_url(item), {"action": "resolve", "response": "Уточняем время"})
        page = self.client.post(self.review_url(item), {"action": "reopen"})
        self.assertContains(page, "Запрос отмечен необработанным.")
        self.assertContains(page, "Отметить обработанным")
        self.assertNotContains(page, "Отметить необработанным")
        item.refresh_from_db()
        self.assertEqual(item.status, InstructorRequest.Status.PENDING)
        self.assertEqual(item.response, "Уточняем время")
        self.assertIsNone(item.reviewed_at)
        self.assertIsNone(item.reviewed_by)

        self.client.post(self.review_url(item), {"action": "resolve", "response": item.response})
        self.client.force_login(self.instructor_account)
        self.submit_request(InstructorRequest.Kind.ABSENCE)
        self.client.force_login(self.admin)
        self.assertContains(self.client.post(self.review_url(item), {"action": "reopen"}), "уже есть необработанный запрос")
        item.refresh_from_db()
        self.assertEqual(item.status, InstructorRequest.Status.RESOLVED)

    def test_request_slot_editor_keeps_validation_and_saved_state_on_same_page(self):
        item = self.absence_request()
        start = timezone.localtime(self.slot.starts_at)
        values = {
            "action": "save_slot", "instructor": self.instructor.pk, "day": start.date(),
            "start_time": start.time().strftime("%H:%M"), "duration_minutes": 75,
            "service": Slot.Service.SNOWBOARD, "slot_version": self.slot.version,
        }
        conflict = self.client.post(self.review_url(item), {**values, "instructor": self.other_instructor.pk})
        self.assertContains(conflict, "Слот пересекается")
        self.assertContains(conflict, 'id="slot-editor" open')
        stale = self.client.post(self.review_url(item), {**values, "slot_version": "устарело"})
        self.assertContains(stale, "Слот уже изменён")
        page = self.client.post(self.review_url(item), values)
        self.assertContains(page, "Изменения слота сохранены.")
        self.assertContains(page, "Сейчас в расписании")
        self.slot.refresh_from_db()
        self.assertEqual(self.slot.duration_minutes, 75)
        self.assertEqual(self.slot.service, Slot.Service.SNOWBOARD)
        self.assertContains(self.client.post(self.review_url(item), values), "исходный слот изменился")

    def test_slot_editor_cannot_overwrite_reserved_or_occupied_slot(self):
        item = self.absence_request()
        hold = Booking.objects.create(
            client=self.customer, slot=self.slot, created_by=self.customer_account,
            status=Booking.Status.HOLD, expires_at=timezone.now() + timedelta(minutes=5),
        )
        self.assertContains(self.client.post(self.review_url(item), {"action": "save_slot"}), "Слот в резерве")
        hold.status = Booking.Status.CONFIRMED
        hold.expires_at = None
        hold.save()
        response = self.client.post(self.review_url(item), {"action": "save_slot"})
        self.assertContains(response, "Занятый слот нельзя изменить")
        self.assertNotContains(response, 'id="slot-editor"')

    def test_admin_can_close_absence_slot_and_cancel_confirmed_booking(self):
        booking = Booking.objects.create(
            client=self.customer, slot=self.slot, created_by=self.customer_account, status=Booking.Status.CONFIRMED,
        )
        item = self.absence_request()
        self.assertContains(self.client.get(self.review_url(item)), reverse("transfer_calendar", kwargs={"booking_id": booking.pk}))
        for _ in range(2):
            self.assertRedirects(
                self.client.post(self.review_url(item), {"action": "close"}), self.review_url(item),
            )
        item.refresh_from_db()
        booking.refresh_from_db()
        self.slot.refresh_from_db()
        self.assertEqual(item.status, InstructorRequest.Status.CLOSED)
        self.assertTrue(self.slot.blocked)
        self.assertEqual(booking.status, Booking.Status.CANCELLED)
        change = booking.changes.get()
        self.assertEqual(change.initiator, BookingChange.Initiator.PARK)
        self.assertEqual(change.actor, self.admin)

        self.client.force_login(self.customer_account)
        detail = self.client.get(reverse("booking_detail", kwargs={"booking_id": booking.pk}))
        self.assertContains(detail, "Отменена")
        self.assertContains(detail, "Инструктор не сможет провести занятие.")
        self.assertNotContains(detail, "Личное объяснение инструктору")

    def test_absence_flow_releases_active_hold_and_keeps_slot_closed(self):
        hold = Booking.objects.create(
            client=self.customer, slot=self.slot, created_by=self.customer_account,
            status=Booking.Status.HOLD, expires_at=timezone.now() + timedelta(minutes=5),
        )
        item = self.absence_request()
        edit = self.client.get(reverse("edit_slot", kwargs={"slot_id": self.slot.pk}))
        self.assertRedirects(edit, reverse("schedule"), fetch_redirect_response=False)
        self.assertRedirects(
            self.client.post(self.review_url(item), {"action": "close"}), self.review_url(item),
        )
        self.slot.refresh_from_db()
        self.assertTrue(self.slot.blocked)
        self.assertFalse(Booking.objects.filter(pk=hold.pk).exists())

        self.client.force_login(self.customer_account)
        self.assertRedirects(
            self.client.post(reverse("confirm_hold", kwargs={"booking_id": hold.pk})),
            reverse("portal_calendar"), fetch_redirect_response=False,
        )
        self.assertFalse(Booking.objects.filter(slot=self.slot).exists())

    def test_completed_lesson_cannot_be_cancelled_from_absence_request(self):
        lesson = Booking.objects.create(
            client=self.customer, slot=self.slot, created_by=self.admin,
            status=Booking.Status.CONFIRMED, completed_at=timezone.now(),
        )
        item = self.absence_request()
        self.assertNotContains(self.client.get(self.review_url(item)), 'value="close"')
        self.assertContains(self.client.post(self.review_url(item), {"action": "close"}), "Занятие уже проведено")
        lesson.refresh_from_db()
        self.assertEqual(lesson.status, Booking.Status.CONFIRMED)
        self.assertFalse(lesson.changes.exists())

    def test_absence_request_cannot_close_independently_changed_slot(self):
        item = self.absence_request()
        new_time = self.slot.starts_at + timedelta(hours=2)
        Slot.objects.filter(pk=self.slot.pk).update(starts_at=new_time)
        detail = self.client.post(self.review_url(item), {"action": "close"})
        self.assertContains(detail, "для исходного времени и инструктора")
        item.refresh_from_db()
        self.slot.refresh_from_db()
        self.assertEqual(item.status, InstructorRequest.Status.PENDING)
        self.assertEqual(self.slot.starts_at, new_time)
        self.assertFalse(self.slot.blocked)
