"""Routes of the Careiko public API: /api/public/careiko/v1/ (ZA-CHAT-004 §3.1)."""
from django.urls import path

from . import views

app_name = "careiko"

urlpatterns = [
    path("config", views.config),
    path("messages", views.messages),
    path("events", views.events),
    path("health", views.health),
]
