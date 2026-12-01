from django import template

from crm.identity import format_phone


register = template.Library()
register.filter("phone_display", format_phone)
