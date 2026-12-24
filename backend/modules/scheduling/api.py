"""Public interface of the scheduling module (D04).

This is the ONLY module other domain modules may import from `modules.scheduling`.
Everything else (models, services, domain rules) is private. Enforced by import-linter.
"""
from .history import booking_history
from .services import (
    assign_doctor,
    book,
    booking_counts,
    cancel,
    confirm,
    confirm_from_provider,
    create_slots,
    decline_from_provider,
    follow_up_booking,
    forecast_week,
    future_bookings_of,
    get_booking,
    get_slot,
    in_flight_counts,
    keep,
    list_bookings,
    list_bookings_for_provider,
    list_open_slots,
    mark_attendance,
    monthly_activity,
    open_slot_places,
    open_slots_of_provider,
    open_slots_with_doctor,
    overdue_requests,
    patients_with_upcoming_visits,
    provider_load,
    report,
    reschedule,
    today_counts,
    upcoming_with_doctor,
    usual_confirmation_hours,
    visits_since,
    waiting_requests,
    weekly_activity,
    withdraw_slot,
    withdraw_slots,
)

__all__ = [
    "assign_doctor",
    "weekly_activity",
    "future_bookings_of",
    "keep",                                       # DEV-390
    "book", "booking_counts", "booking_history", "cancel", "confirm", "confirm_from_provider",
    "follow_up_booking",                          # DEV-818
    "in_flight_counts",
    "create_slots", "decline_from_provider",
    "forecast_week", "get_booking", "get_slot",
    "list_bookings", "list_bookings_for_provider", "list_open_slots",
    "patients_with_upcoming_visits", "mark_attendance", "open_slot_places",
    "open_slots_with_doctor", "open_slots_of_provider", "upcoming_with_doctor",
    "monthly_activity",
    "overdue_requests", "provider_load", "report", "reschedule", "today_counts",
    "usual_confirmation_hours", "visits_since", "waiting_requests", "withdraw_slot",
    "withdraw_slots",
]
