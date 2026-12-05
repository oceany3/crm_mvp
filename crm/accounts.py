from django.core.exceptions import ValidationError
from django.db import transaction

from .identity import matches_stored_name
from .models import Account, Client, ClientCardChange, Instructor


PHONE_CONFLICT = "Этот телефон уже используется другой карточкой или учётной записью."
PROFILE_MODELS = {Account.Role.CLIENT: Client, Account.Role.INSTRUCTOR: Instructor}


@transaction.atomic
def create_account(full_name, phone, role, *, self_registration=False):
    if Account.objects.filter(phone=phone).exists():
        raise ValidationError("Учётная запись с таким телефоном уже существует.")
    for role_value, model in PROFILE_MODELS.items():
        if role != role_value and model.objects.filter(phone=phone).exists():
            raise ValidationError(PHONE_CONFLICT)
    if self_registration:
        card = Client.objects.filter(phone=phone).first()
        if card and not matches_stored_name(card.full_name, full_name):
            raise ValidationError("Проверьте имя и телефон клиента либо обратитесь к администратору.")
    account = Account(full_name=full_name, phone=phone, role=role)
    account.set_unusable_password()
    account.save()
    link_profile(account)
    return account


def link_profile(account):
    model = PROFILE_MODELS.get(account.role)
    if model is None:
        return
    profile, _ = model.objects.get_or_create(
        phone=account.phone, defaults={"full_name": account.full_name, "account": account},
    )
    if profile.account_id and profile.account_id != account.pk:
        raise ValidationError("Этот телефон уже связан с другой учётной записью.")
    if profile.account_id is None:
        if not matches_stored_name(profile.full_name, account.full_name):
            raise ValidationError("Имя в существующей карточке отличается. Проверьте имя и телефон.")
        profile.account = account
        profile.save(update_fields=["account"])


@transaction.atomic
def update_profile_contacts(profile, full_name, phone, *, actor):
    profile = type(profile).objects.select_for_update().get(pk=profile.pk)
    account_id = profile.account_id
    owners = Account.objects.filter(phone=phone)
    if owners.exclude(pk=account_id).exists():
        raise ValidationError(PHONE_CONFLICT)

    for model in PROFILE_MODELS.values():
        others = model.objects.filter(phone=phone)
        if isinstance(profile, model):
            others = others.exclude(pk=profile.pk)
        if account_id:
            others = others.exclude(account_id=account_id)
        if others.exists():
            raise ValidationError(PHONE_CONFLICT)

    if account_id:
        account = Account.objects.select_for_update().get(pk=account_id)
        account.full_name, account.phone = full_name, phone
        account.save(update_fields=["full_name", "phone"])
    else:
        role = Account.Role.CLIENT if isinstance(profile, Client) else Account.Role.INSTRUCTOR
        account = Account(full_name=full_name, phone=phone, role=role)
        account.set_unusable_password()
        account.save()
        profile.account = account
        profile.save(update_fields=["account"])

    # A previous role change may have left two profiles for the same person.
    for model in PROFILE_MODELS.values():
        linked = model.objects.select_for_update().filter(account=account).first()
        if linked is None:
            continue
        changes = {}
        for field, value in (("full_name", full_name), ("phone", phone)):
            previous = getattr(linked, field)
            if previous != value:
                changes[field] = {"before": previous, "after": value}
                setattr(linked, field, value)
        if changes:
            linked.save(update_fields=changes.keys())
            if model is Client:
                ClientCardChange.objects.create(client=linked, actor=actor, changes=changes)
