import re
import unicodedata

from django.core.exceptions import ValidationError


PHONE_EXAMPLE = "+7 (919) 123-45-67"
PHONE_ERROR = f"Введите телефон в формате {PHONE_EXAMPLE}."
_SEPARATORS = r"[\s\-\u2011\u2013]"
_DIGIT_GROUPS = rf"[0-9]+(?:{_SEPARATORS}+[0-9]+)*"
_PLAIN_PHONE = re.compile(rf"\+?{_DIGIT_GROUPS}")
_GROUPED_PHONE = re.compile(rf"(?:\+?[78]\s*)?\([0-9]{{3}}\){_SEPARATORS}*{_DIGIT_GROUPS}")
_RUSSIAN_PHONE = re.compile(r"\+7([0-9]{10})")


def normalize_phone(value):
    """Keep the digits of a search query or normalize a complete +7 phone."""
    value = value.strip()
    digits = re.sub(r"[^0-9]", "", value)
    if not value.startswith("+"):
        if len(digits) == 10:
            return "+7" + digits
        if len(digits) == 11 and digits.startswith("8"):
            return "+7" + digits[1:]
    return "+" + digits


def phone_has_valid_syntax(value):
    return bool(_PLAIN_PHONE.fullmatch(value) or _GROUPED_PHONE.fullmatch(value))


def is_russian_phone(value):
    match = _RUSSIAN_PHONE.fullmatch(value)
    return bool(match and any(digit != "0" for digit in match[1]))


def format_phone(value):
    match = _RUSSIAN_PHONE.fullmatch(value or "")
    if not match:
        return value or ""
    digits = match[1]
    return f"+7 ({digits[:3]}) {digits[3:6]}-{digits[6:8]}-{digits[8:]}"


def normalize_name(value):
    return unicodedata.normalize("NFC", " ".join(value.split()))


def name_without_patronymic(value):
    """Render the old free-text name in either of the two common Russian name orders."""
    parts = normalize_name(value or "").split()
    if len(parts) >= 3:
        for index in (1, len(parts) - 1):
            if parts[index].casefold().endswith(("ич", "овна", "евна", "ична")):
                del parts[index]
                break
    return " ".join(parts)


def matches_stored_name(stored, entered):
    entered = normalize_name(entered).casefold()
    if entered == normalize_name(stored).casefold():
        return True
    names = name_without_patronymic(stored).casefold().split()
    return len(names) == 2 and sorted(names) == sorted(entered.split())


def validate_full_name(value):
    parts = value.split()
    for part in parts:
        for segment in re.split(r"[-‑'’]", part):
            if not segment or not segment[0].isalpha() or not all(
                character.isalpha() or unicodedata.category(character).startswith("M")
                for character in segment
            ):
                raise ValidationError(
                    "В имени допустимы буквы, пробелы, дефисы и апострофы.", code="invalid_name",
                )
    if len(parts) != 2:
        raise ValidationError("Укажите фамилию и имя без отчества.", code="name_parts")
