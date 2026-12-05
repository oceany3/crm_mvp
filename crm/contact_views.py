from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .accounts import update_profile_contacts
from .auth import administrator_required, client_required, current_client
from .forms import RegistrationForm
from .identity import name_without_patronymic
from .models import Client, Instructor


def contact_form(request, profile, *, back_url, title, personal=False):
    form = RegistrationForm(
        request.POST if request.method == "POST" else None,
        initial={"full_name": name_without_patronymic(profile.full_name), "phone": profile.phone},
    )
    if form.is_valid():
        try:
            update_profile_contacts(profile, actor=request.user, **form.cleaned_data)
        except ValidationError as error:
            form.add_error("phone", error)
        else:
            messages.success(request, "Данные сохранены. Для входа используйте актуальные фамилию, имя и телефон.")
            return redirect(back_url)
    return render(request, "crm/contact_form.html", {
        "form": form, "back_url": back_url, "title": title, "profile": profile, "personal": personal,
        "instructor": isinstance(profile, Instructor),
    })


@never_cache
@client_required
@require_http_methods(["GET", "POST"])
def edit_my_profile(request):
    return contact_form(
        request, current_client(request), back_url=reverse("client_profile"), title="Изменить профиль", personal=True,
    )


@never_cache
@administrator_required
@require_http_methods(["GET", "POST"])
def edit_client_contacts(request, client_id):
    client = get_object_or_404(Client, pk=client_id)
    return contact_form(
        request, client, back_url=reverse("client_card", args=[client.pk]), title="Карточка клиента",
    )


@never_cache
@administrator_required
@require_http_methods(["GET", "POST"])
def edit_instructor_contacts(request, instructor_id):
    instructor = get_object_or_404(Instructor, pk=instructor_id)
    return contact_form(request, instructor, back_url=reverse("users"), title="Карточка инструктора")
