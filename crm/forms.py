from datetime import timedelta, timezone

from django import forms

from .identity import (
    PHONE_ERROR, PHONE_EXAMPLE, format_phone, is_russian_phone, matches_stored_name, normalize_name, normalize_phone,
    phone_has_valid_syntax, validate_full_name,
)
from .models import Account, BookingChange, Client, Instructor, Slot


DUPLICATE_PHONE = "Карточка с таким телефоном уже существует."


class FullNameField(forms.CharField):
    def __init__(self, *, validate_name=True):
        self.validate_name = validate_name
        super().__init__(
            label="Фамилия и имя", max_length=150,
            widget=forms.TextInput(attrs={"autocomplete": "name", "autocapitalize": "words"}),
            error_messages={"required": "Укажите фамилию и имя."},
        )

    def clean(self, value):
        value = normalize_name(super().clean(value))
        if self.validate_name:
            validate_full_name(value)
        return value


class PhoneField(forms.CharField):
    default_error_messages = {"required": "Укажите телефон.", "unique": DUPLICATE_PHONE}

    def __init__(self, *, accept_stored_account=False):
        self.accept_stored_account = accept_stored_account
        super().__init__(
            label="Телефон",
            max_length=40,
            widget=forms.TextInput(attrs={
                "type": "tel", "autocomplete": "tel", "inputmode": "tel",
                "placeholder": PHONE_EXAMPLE, "data-phone-mask": "",
            }),
        )

    def clean(self, value):
        value = super().clean(value)
        if not phone_has_valid_syntax(value):
            raise forms.ValidationError(PHONE_ERROR, code="invalid_phone")
        phone = normalize_phone(value)
        if is_russian_phone(phone):
            return phone
        if self.accept_stored_account and Account.objects.filter(phone=phone).exists():
            return phone
        raise forms.ValidationError(PHONE_ERROR, code="invalid_phone")

    def prepare_value(self, value):
        if isinstance(value, str) and phone_has_valid_syntax(value.strip()):
            phone = normalize_phone(value)
            if is_russian_phone(phone):
                return format_phone(phone)
        return value


class RegistrationForm(forms.Form):
    full_name = FullNameField()
    phone = PhoneField()


class LoginForm(forms.Form):
    full_name = FullNameField(validate_name=False)
    phone = PhoneField(accept_stored_account=True)

    def clean(self):
        data = super().clean()
        if "full_name" in data:
            try:
                validate_full_name(data["full_name"])
            except forms.ValidationError as error:
                # Preserve credentials entered before name validation was introduced.
                name = Account.objects.filter(phone=data.get("phone")).values_list("full_name", flat=True).first()
                if not name or not matches_stored_name(name, data["full_name"]):
                    self.add_error("full_name", error)
        return data


class ClientForm(forms.ModelForm):
    full_name = FullNameField()
    phone = PhoneField()

    class Meta:
        model = Client
        fields = ["full_name", "phone", "equipment_note", "comment"]
        widgets = {
            "equipment_note": forms.Textarea(attrs={"rows": 2}),
            "comment": forms.Textarea(attrs={"rows": 2}),
        }


class ClientNotesForm(ClientForm):
    full_name = None
    phone = None

    class Meta(ClientForm.Meta):
        fields = ["source", "equipment_note", "comment"]
        labels = {"source": "Откуда клиент узнал о парке (необязательно)"}


class CalendarForm(forms.Form):
    day = forms.DateField(
        label="Дата", required=False, input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    instructor = forms.ModelChoiceField(
        label="Инструктор", queryset=Instructor.objects.order_by("full_name"),
        required=False, empty_label="Все инструкторы",
    )

    def __init__(self, *args, own_schedule=False, **kwargs):
        super().__init__(*args, **kwargs)
        if own_schedule:
            self.fields.pop("instructor")


MANAGED_ROLES = [(role.value, role.label) for role in (Account.Role.INSTRUCTOR, Account.Role.CLIENT, Account.Role.MANAGER)]


class AccountForm(RegistrationForm):
    role = forms.ChoiceField(label="Роль", choices=MANAGED_ROLES)


class AccountAccessForm(forms.Form):
    role = forms.ChoiceField(label="Роль", choices=MANAGED_ROLES)
    is_active = forms.BooleanField(label="Разрешён вход", required=False)


class SlotForm(forms.Form):
    instructor = forms.ModelChoiceField(
        label="Инструктор", queryset=Instructor.objects.order_by("full_name"), empty_label="Выберите инструктора",
    )
    day = forms.DateField(
        label="Дата", input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
    )
    start_time = forms.TimeField(label="Время начала", widget=forms.TimeInput(
        format="%H:%M", attrs={"type": "time", "step": 60},
    ))
    duration_minutes = forms.IntegerField(label="Длительность, мин", min_value=1, max_value=32767)
    service = forms.ChoiceField(
        label="Услуга", choices=[("", "Выберите услугу"), *Slot.Service.choices],
    )
    blocked = forms.BooleanField(label="Закрыть слот для записи", required=False)
    slot_version = forms.CharField(max_length=64, required=False, widget=forms.HiddenInput)

    def clean(self):
        data = super().clean()
        if "day" in data and "start_time" in data:
            try:
                starts_at = forms.SplitDateTimeField().compress([data["day"], data["start_time"]])
                # Guard against dates at the limits of the supported datetime range.
                starts_at.astimezone(timezone.utc) + timedelta(minutes=data.get("duration_minutes", 1))
                data["starts_at"] = starts_at
            except forms.ValidationError as error:
                self.add_error("start_time", error)
            except OverflowError:
                self.add_error("day", "Выберите другую дату.")
        return data


class BookingChangeForm(forms.ModelForm):
    initiator = forms.ChoiceField(label="Инициатор отмены", choices=BookingChange.Initiator.choices)
    close_slot = forms.BooleanField(label="Закрыть слот для записи", required=False)
    slot_version = forms.CharField(max_length=64, required=False, widget=forms.HiddenInput)

    class Meta:
        model = BookingChange
        fields = ["reason", "comment", "initiator"]
        labels = {"reason": "Причина", "comment": "Комментарий"}
        widgets = {"comment": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, admin_cancellation=False, transfer=False, **kwargs):
        super().__init__(*args, **kwargs)
        if not admin_cancellation:
            self.fields.pop("initiator")
            self.fields.pop("close_slot")
        if not transfer:
            self.fields.pop("slot_version")

    def clean(self):
        data = super().clean()
        if data.get("close_slot") and data.get("initiator") == BookingChange.Initiator.CLIENT:
            self.add_error("close_slot", "Закрыть слот можно при отмене по инициативе парка или инструктора.")
        return data
