from functools import wraps

from django.contrib.auth.backends import BaseBackend
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.urls import reverse

from .identity import normalize_name
from .models import Account


class PhoneBackend(BaseBackend):
    def authenticate(self, request, full_name, phone):
        account = Account.objects.filter(phone=phone, is_active=True).first()
        if account and normalize_name(account.full_name).casefold() == normalize_name(full_name).casefold():
            return account
        return None

    def get_user(self, user_id):
        return Account.objects.filter(pk=user_id, is_active=True).first()


def role_required(role):
    def decorate(view):
        @wraps(view)
        def checked(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path(), reverse("login"))
            if request.user.role != role:
                raise PermissionDenied
            return view(request, *args, **kwargs)

        return checked

    return decorate


administrator_required = role_required(Account.Role.ADMIN)
instructor_required = role_required(Account.Role.INSTRUCTOR)
client_required = role_required(Account.Role.CLIENT)


def current_client(request):
    profile = getattr(request.user, "client_profile", None)
    if profile is None:
        raise PermissionDenied
    return profile
