"""Careiko: the segregated public Zoiko Access chatbot service (ZA-CHAT-004).

Phase A only (ZA-CHAT-001): anonymous, deterministic, approved-content-only
navigation for public website visitors. This package deliberately imports
nothing from the platform's domain modules (no patient, tenant, clinical,
claims or ZoikoSuite access) and nothing from foundation: its only inputs are
the versioned public knowledge in `knowledge.py` and the validated request
envelope in `service.py`.
"""
