"""Public interface of the trust module (D01).

This is the ONLY module other domain modules may import from `modules.trust`.
Everything else (models, services, domain rules) is private. Enforced by import-linter.
"""
from . import emergency
from .access import access_overview, narrow_access, proxy_person_of
from .age_review import end_access, keep_access
from .auth import (
    LoginResult,
    PasswordChange,
    change_password,
    end_session,
    list_sessions,
    login,
    register_patient,
    revoke_sessions,
    set_password,
)
from .clinic_oncall import add_clinic_shift, clinic_people, clinic_rota
from .code_sign_in import choose_account as choose_code_account
from .code_sign_in import request_code as request_sign_in_code
from .code_sign_in import verify_code as verify_sign_in_code
from .death import death_dates, death_of, record_death, withdraw_death
from .dev_auth import Authenticated, authenticate
from .directory import actor_labels, counts, inactive_actors, patient_registry, staff_directory
from .display_names import (
    clear_display_name,
    display_name_of,
    display_names,
    set_display_name,
)
from .email_flows import (
    EmailChange,
    email_status,
    login_email_of_actor,
    request_password_reset,
    reset_password,
    send_verification,
    set_email,
    verified_login_email_of_actor,
    verify_email,
    withdraw_email_verification,
)
from .family import (
    adult_proxy_persons,
    adult_reviews_due,
    approve_family_member,
    approved_family_grants,
    ask_for_proof,
    get_family_grant,
    list_family,
    mark_proof_received,
    pending_family_count,
    pending_family_requests,
    reject_family_member,
    request_family_member,
    resume_family_member,
    review_adult_grant,
    suspend_family_member,
    withdraw_family_member,
)
from .identities import change as change_identity
from .identities import mine as my_identities
from .identity_match import decide as decide_match
from .identity_match import export_case as export_match_case
from .identity_match import (
    held_people,
    linked_people,
    list_cases,
    open_case_people,
    rebuild_match_keys,
)
from .identity_merge import canonical_person_ref, merge_of, records_checked, repairs_of
from .identity_merge import merge as merge_people
from .identity_merge import unmerge as unmerge_people
from .identity_proof import history as identity_history
from .identity_proof import record_check as record_identity_check
from .identity_proof import refresh_expired as refresh_expired_identities
from .identity_proof import status_of as identity_status_of
from .identity_proof import withdraw as withdraw_identity_check
from .identity_rule import set_requirement as set_records_identity_requirement
from .identity_rule import status as records_identity_status
from .identity_rule import unverified_own as records_unverified
from .incidents import (
    add_incident,
    assess_incident,
    check_handoff,
    flag_safety,
    followup_summary,
    get_incident,
    incident_dict,
    incident_ever_opened,
    incidents_at_once,
    list_incidents,
    open_platform_incident,
    recent_restorations,
    record_followup,
    record_handoff,
    record_system_incident,
    resolve_incident,
    serious_incident_summary,
    set_affected,
    still_owed,
)
from .models import ActorType, CareBasis, Nation, Status, TenantType
from .name_checks import BASES as NAME_CHECK_BASES
from .name_checks import states as name_check_states
from .name_checks import verified_providers, verify_name, withdraw_check
from .onboarding import onboard_customer, set_customer_country, set_customer_sign_up
from .oncall import acknowledge as acknowledge_incident
from .oncall import add_shift as add_on_call_shift
from .oncall import assign as assign_incident
from .oncall import end_shift as end_on_call_shift
from .oncall import rota as on_call_rota
from .oncall import staff_choices as on_call_staff
from .oncall import timeline as incident_timeline
from .people import (
    approve_proxy_grant,
    care_patients,
    care_team_of,
    create_person,
    end_care_links,
    end_care_relationship,
    ensure_care_relationship,
    guardian_email_targets,
    guardian_logins,
    link_person_to_actor,
    link_person_to_site,
    message_languages,
    own_login_of_person,
    own_person_of,
    people_at_site,
    person_at_site,
    person_exists,
    preferred_language,
    propose_proxy_grant,
    reachable_persons,
    relationship_verified,
    relationships_verified,
    revoke_proxy_grant,
    set_care_contested,
    set_preferred_language,
    start_care_relationship,
    verified_login_email_of_person,
)
from .profile import get_person_profiles, patient_age, profile_summary_for, set_person_profile
from .qualifications import (
    add_qualification,
    credentials_allow,
    decide_qualification,
    grant_privilege,
    holds_specialty,
    privilege_allows,
    privileges_enforced,
    privileges_for,
    registration_expiring,
    registration_in_force,
    registration_lapsed,
    set_privileges_enforced,
    withdraw_privilege,
)
from .qualifications import list_for as qualifications_for
from .qualifications import shown_to_patients as patient_qualifications
from .releases import add_release, list_releases
from .requalification import (
    failed_requalifications,
    list_requalifications,
    record_requalification,
    record_requalification_followup,
)
from .safety_reporting import (
    acknowledge_notice,
    list_received_notices,
    list_reporting_limits,
    list_sent_notices,
    mark_reported,
    send_notice,
    set_incident_country,
    set_reporting_limit,
)
from .services import (
    MAX_RESPONSE_TARGET_HOURS,
    URGENT_CHANNELS,
    active_roles,
    actors_with_role,
    assign_role,
    booking_system_of,
    business_hours_of,
    clinic_quiet_hours_of,
    clinicians_at,
    confirm_urgent_contact,
    context_for,
    create_organization,
    create_tenant,
    end_assignment,
    get_organization,
    is_clinician_at,
    list_tenants,
    nation_of,
    organization_names,
    overview,
    patients_by_region,
    region_of,
    register_actor,
    response_target_hours,
    role_counts_outside,
    role_info,
    set_actor_status,
    set_booking_system,
    set_business_hours,
    set_clinic_quiet_hours,
    set_nation,
    set_region,
    set_response_target,
    set_self_registration,
    set_urgent_channels,
    site_setup,
    tenant_country,
    tenant_public_id,
    urgent_channels_for_actor,
    urgent_channels_of,
    urgent_contact_of,
    verified_emails_for_role,
)
from .sso import finish as sso_finish
from .sso import public_providers as sso_providers
from .sso import start as sso_start
from .sso_rule import set_staff_domains as set_staff_sso_domains
from .sso_rule import set_staff_requirement as set_staff_sso_requirement
from .sso_rule import status as staff_sso_status
from .staff_admin import (
    INVITABLE_ROLES,
    ROLES_BY_CUSTOMER_TYPE,
    add_member_role,
    end_member_role,
    invite_colleague,
    invite_staff,
    resend_invitation,
    roles_allowed_here,
    set_member_status,
)
from .support_access import MINUTES as SUPPORT_MINUTES
from .support_access import SCOPES as SUPPORT_SCOPES
from .support_access import can_decide as can_decide_support_access
from .support_access import decide as decide_support_access
from .support_access import end as end_support_access
from .support_access import listing as support_access_list
from .support_access import request as request_support_access
from .support_access import requester_label as support_requester_label
from .support_access import use as use_support_access
from .suspensions import (
    cancel_change,
    change_target,
    decide_change,
    list_changes,
    request_change,
)
from .two_step import RECHECK_AFTER as TWO_STEP_RECHECK_AFTER
from .two_step import admin_reset as admin_reset_two_step
from .two_step import finish_set_up as finish_two_step_set_up
from .two_step import finish_sign_in as finish_two_step_sign_in
from .two_step import needs_recheck as two_step_needs_recheck
from .two_step import new_recovery_codes, staff_two_step_required, staff_without_two_step
from .two_step import recheck as recheck_two_step
from .two_step import set_staff_requirement as set_staff_two_step_requirement
from .two_step import start_set_up as start_two_step_set_up
from .two_step import status as two_step_status
from .two_step import switch_off as switch_off_two_step

__all__ = [
    "choose_code_account", "request_sign_in_code", "verify_sign_in_code",     # DEV-896
    "actors_with_role",
    "acknowledge_notice", "list_received_notices", "list_reporting_limits", "list_sent_notices",
    "mark_reported", "send_notice", "set_incident_country", "set_reporting_limit",
    "add_clinic_shift", "clinic_people", "clinic_rota",                  # TC45
    "acknowledge_incident", "assign_incident", "incident_timeline", "on_call_staff",
    "add_on_call_shift", "check_handoff", "end_on_call_shift", "flag_safety", "on_call_rota",
    "add_member_role", "end_member_role", "roles_allowed_here",
    "ActorType", "Authenticated", "CareBasis", "INVITABLE_ROLES", "LoginResult", "Status",
    "TenantType", "active_roles", "actor_labels", "approve_proxy_grant", "assign_role",
    "inactive_actors", "incident_dict",
    "authenticate", "care_patients", "care_team_of", "context_for", "counts", "create_organization",
    "tenant_public_id",
    "create_person", "create_tenant", "email_status", "login_email_of_actor",
    "verified_login_email_of_actor", "withdraw_email_verification", "end_assignment",
    "end_care_relationship",
    "ensure_care_relationship", "get_organization", "invite_colleague", "invite_staff",
    "is_clinician_at",
    "link_person_to_actor", "list_releases", "list_tenants", "login", "add_release",
    "add_incident", "assess_incident", "get_incident", "list_incidents",
    "incident_ever_opened", "open_platform_incident",
    "incidents_at_once",                                                     # G-04, DEV-479
    "recent_restorations", "record_followup", "followup_summary",
    "record_requalification", "record_requalification_followup", "list_requalifications",
    "failed_requalifications",                                              # AT54, DEV-866
    "record_handoff", "set_affected",
    "record_system_incident", "resolve_incident", "serious_incident_summary", "still_owed",
    "cancel_change", "change_target", "decide_change", "list_changes", "request_change",
    "onboard_customer", "organization_names", "set_customer_country", "set_customer_sign_up",
    "sso_finish", "sso_providers", "sso_start", "set_staff_sso_requirement", "staff_sso_status",
    "set_records_identity_requirement", "set_staff_sso_domains", "records_identity_status",
    "records_unverified",
    "change_identity", "my_identities",
    "access_overview", "narrow_access", "proxy_person_of", "end_access", "keep_access",
    "tenant_country", "tenant_public_id",
    "verified_emails_for_role", "clinicians_at",
    "overview", "own_person_of", "patient_registry", "person_exists", "profile_summary_for",
    "link_person_to_site", "people_at_site", "person_at_site", "end_care_links",
    "MAX_RESPONSE_TARGET_HOURS", "response_target_hours", "set_response_target",
    "business_hours_of", "set_business_hours", "clinic_quiet_hours_of",
    "set_clinic_quiet_hours", "guardian_email_targets",
    "URGENT_CHANNELS", "urgent_channels_of", "set_urgent_channels", "urgent_channels_for_actor",
    "booking_system_of", "set_booking_system",
    "canonical_person_ref", "merge_of", "merge_people", "unmerge_people",
    "records_checked", "repairs_of",
    "decide_match", "export_match_case", "identity_history", "identity_status_of",
    "linked_people", "list_cases",
    "open_case_people", "held_people", "rebuild_match_keys", "record_identity_check",
    "refresh_expired_identities", "withdraw_identity_check",
    "adult_proxy_persons", "adult_reviews_due", "review_adult_grant",
    "approve_family_member", "approved_family_grants", "ask_for_proof", "mark_proof_received",
    "resume_family_member", "suspend_family_member", "get_family_grant", "list_family",
    "pending_family_count", "pending_family_requests",
    "reject_family_member", "request_family_member", "withdraw_family_member",
    "get_person_profiles",
    "death_dates", "death_of", "record_death", "withdraw_death",
    "set_person_profile", "propose_proxy_grant", "reachable_persons", "register_actor",
    "register_patient", "relationship_verified", "relationships_verified",
    "request_password_reset", "resend_invitation",
    "EmailChange", "PasswordChange", "preferred_language", "message_languages",
    "set_preferred_language",
    "verified_login_email_of_person", "own_login_of_person", "guardian_logins",
    "clear_display_name",
    "display_name_of", "display_names", "NAME_CHECK_BASES", "verified_providers", "verify_name",
    "withdraw_check", "name_check_states",
    "add_qualification", "decide_qualification", "grant_privilege", "privileges_for",
    "withdraw_privilege", "holds_specialty", "patient_age", "qualifications_for",
    "patient_qualifications",
    "privilege_allows",
    "privileges_enforced", "set_privileges_enforced", "region_of", "set_region",
    "nation_of", "set_nation", "Nation",
    "patients_by_region", "confirm_urgent_contact", "urgent_contact_of", "emergency",
    "credentials_allow", "registration_expiring",
    "registration_in_force", "registration_lapsed",
    "role_counts_outside", "site_setup", "ROLES_BY_CUSTOMER_TYPE",
    "set_display_name", "change_password", "set_email", "reset_password",
    "revoke_proxy_grant",
    "revoke_sessions", "send_verification", "list_sessions", "end_session",
    # Short-term support access (DEV-381)
    "SUPPORT_MINUTES", "SUPPORT_SCOPES", "can_decide_support_access", "decide_support_access",
    "end_support_access", "support_access_list", "request_support_access", "use_support_access",
    "support_requester_label",
    # Two-step sign-in (DEV-380)
    "TWO_STEP_RECHECK_AFTER", "admin_reset_two_step", "finish_two_step_set_up",
    "finish_two_step_sign_in",
    "two_step_needs_recheck", "new_recovery_codes", "recheck_two_step",
    "set_staff_two_step_requirement", "staff_without_two_step", "staff_two_step_required",
    "start_two_step_set_up",
    "two_step_status", "switch_off_two_step",
    "role_info", "set_actor_status", "set_care_contested", "set_member_status", "set_password",
    "set_self_registration", "staff_directory", "start_care_relationship", "verify_email",
]
