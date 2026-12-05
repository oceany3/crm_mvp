from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from .accounts import create_account, link_profile
from .auth import administrator_required, role_required
from .forms import AccountAccessForm, AccountForm
from .models import Account, Instructor


@never_cache
@role_required(Account.Role.MANAGER)
@require_GET
def staff_access(request):
    staff = Account.objects.filter(
        role__in=(Account.Role.ADMIN, Account.Role.INSTRUCTOR, Account.Role.MANAGER),
    ).only("full_name", "role", "is_active").order_by("full_name", "pk")
    unlinked = Instructor.objects.filter(account=None).order_by("full_name").values_list("full_name", flat=True)
    return render(request, "crm/staff_access.html", {"staff": staff, "unlinked": unlinked})


@never_cache
@administrator_required
@require_GET
def users(request):
    accounts = Account.objects.select_related("client_profile", "instructor_profile").order_by("full_name", "phone")
    return render(request, "crm/users.html", {
        "accounts": accounts, "unlinked_instructors": Instructor.objects.filter(account=None).order_by("full_name"),
    })


@never_cache
@administrator_required
@require_http_methods(["GET", "POST"])
def new_user(request):
    form = AccountForm(request.POST if request.method == "POST" else None)
    duplicate = None
    if form.is_valid():
        try:
            create_account(**form.cleaned_data)
        except ValidationError as error:
            duplicate = Account.objects.filter(phone=form.cleaned_data["phone"]).first()
            form.add_error("phone", error)
        else:
            messages.success(request, "Учётная запись создана.")
            return redirect("users")
    return render(request, "crm/user_form.html", {"form": form, "duplicate": duplicate})


@never_cache
@administrator_required
@require_http_methods(["GET", "POST"])
def edit_user_access(request, account_id):
    account = get_object_or_404(Account.objects.exclude(role=Account.Role.ADMIN), pk=account_id)
    form = AccountAccessForm(
        request.POST if request.method == "POST" else None,
        initial={"role": account.role, "is_active": account.is_active},
    )
    if form.is_valid():
        try:
            with transaction.atomic():
                account = get_object_or_404(Account.objects.exclude(role=Account.Role.ADMIN), pk=account_id)
                account.role = form.cleaned_data["role"]
                account.is_active = form.cleaned_data["is_active"]
                link_profile(account)
                account.save(update_fields=["role", "is_active"])
        except ValidationError as error:
            form.add_error("role", error)
        else:
            messages.success(request, "Права доступа сохранены.")
            return redirect("users")
    return render(request, "crm/user_form.html", {"form": form, "account": account})
