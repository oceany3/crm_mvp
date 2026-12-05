from django import template

from crm.identity import format_phone, name_without_patronymic


register = template.Library()
register.filter("phone_display", format_phone)
register.filter("person_name", name_without_patronymic)
