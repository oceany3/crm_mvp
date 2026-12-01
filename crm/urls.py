from django.urls import path

from . import booking_views, instructor_views, user_views, views


urlpatterns = [
    path("", views.clients, name="clients"),
    path("login/", views.sign_in, name="login"),
    path("register/", views.register, name="register"),
    path("logout/", views.sign_out, name="logout"),
    path("clients/new/", views.new_client, name="new_client"),
    path("clients/<uuid:client_id>/", views.client_card, name="client_card"),
    path("clients/<uuid:client_id>/notes/", views.edit_client_notes, name="edit_client_notes"),
    path("calendar/", views.schedule, name="schedule"),
    path("calendar/new/", views.manage_slot, name="new_slot"),
    path("calendar/<uuid:slot_id>/edit/", views.manage_slot, name="edit_slot"),
    path("my-schedule/", views.my_schedule, name="my_schedule"),
    path("my-schedule/requests/", instructor_views.instructor_requests, name="instructor_requests"),
    path("my-schedule/<uuid:slot_id>/request/", instructor_views.new_instructor_request, name="new_instructor_request"),
    path("instructor-requests/", instructor_views.admin_instructor_requests, name="admin_instructor_requests"),
    path("instructor-requests/<int:request_id>/", instructor_views.admin_review_instructor_request, name="admin_review_instructor_request"),
    path("users/", user_views.users, name="users"),
    path("users/new/", user_views.new_user, name="new_user"),
    path("users/<uuid:account_id>/access/", user_views.edit_user_access, name="edit_user_access"),
    path("portal/", booking_views.portal, name="portal"),
    path("portal/profile/", booking_views.client_profile, name="client_profile"),
    path("portal/calendar/", views.portal_calendar, name="portal_calendar"),
    path("portal/reserve/<uuid:slot_id>/", booking_views.reserve, name="reserve"),
    path("portal/hold/<int:booking_id>/", booking_views.confirm_hold, name="confirm_hold"),
    path("bookings/<int:booking_id>/", booking_views.booking_detail, name="booking_detail"),
    path("bookings/<int:booking_id>/transfer/", booking_views.transfer_calendar, name="transfer_calendar"),
    path("bookings/<int:booking_id>/transfer/<uuid:slot_id>/", booking_views.change_booking, {"action": "move"}, name="confirm_transfer"),
    path("bookings/<int:booking_id>/change/<str:action>/", booking_views.change_booking, name="change_booking"),
    path("clients/<uuid:client_id>/calendar/", views.schedule, name="booking_schedule"),
    path("clients/<uuid:client_id>/book/<uuid:slot_id>/", views.confirm_booking, name="confirm_booking"),
]
