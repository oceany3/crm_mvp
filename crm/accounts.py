from django.core.exceptions import ValidationError
from django.db import transaction

from .identity import normalize_name
from .models import Account, Client, Instructor


@transaction.atomic
def create_account(full_name, phone, role, *, self_registration=False):
    if Account.objects.filter(phone=phone).exists():
        raise ValidationError("Учётная запись с таким телефоном уже существует.")
    if self_registration:
        card = Client.objects.filter(phone=phone).first()
        if card and normalize_name(card.full_name).casefold() != normalize_name(full_name).casefold():
            raise ValidationError("Проверьте имя и телефон клиента либо обратитесь к администратору.")
    account = Account(full_name=full_name, phone=phone, role=role)
    account.set_unusable_password()
    account.save()
    link_profile(account)
    return account


def link_profile(account):
    model = {Account.Role.INSTRUCTOR: Instructor, Account.Role.CLIENT: Client}[account.role]
    profile, _ = model.objects.get_or_create(
        phone=account.phone, defaults={"full_name": account.full_name, "account": account},
    )
    if profile.account_id and profile.account_id != account.pk:
        raise ValidationError("Этот телефон уже связан с другой учётной записью.")
    if profile.account_id is None:
        profile.account = account
        profile.save(update_fields=["account"])
