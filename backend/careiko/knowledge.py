"""Approved public knowledge for Careiko (ZA-CHAT-003 seed content, Phase A).

This module is the immutable seed content release. In production the same
objects are produced by the separate signed publishing plane (ZA-CHAT-004
§5.3); nothing here may be edited at runtime and no article may be served
unless it is PUBLISHED, current, PUBLIC and owned (ZA-CHAT-003 §3.2).

CTA destinations are site-relative paths verified against the
Zoiko-Access-Website route tree. Per Doc 03 §12.2 the production route
registry (absolute approved URLs per environment) is still a launch blocker
owned by Web Product/Legal; until then the widget resolves these paths
against the website origin and the server rejects any CTA not in this
registry.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone

CONTENT_RELEASE_ID = "pub-careiko-1.0.0-seed"
KNOWLEDGE_RELEASE = "seed-1.0.0"

# ZA-CHAT-003 §2.1 approved collections.
COLLECTIONS: dict[str, str] = {
    "K01": "Platform (Product)",
    "K02": "Prior authorisation (Provider-Payer Ops + Legal)",
    "K03": "Diagnostics (Clinical Partner Ops + Product)",
    "K04": "Stakeholders (Commercial + Product)",
    "K05": "Integration (Solutions Architecture + Security)",
    "K06": "Trust (Privacy + Legal + Security)",
    "K07": "Support (Service Operations)",
    "K08": "Glossary (Product + reviewed SMEs)",
}


@dataclass(frozen=True)
class Cta:
    cta_id: str
    label: str
    url: str  # site-relative path on the public website; see module docstring
    owner: str = "Web Product"
    status: str = "ACTIVE"


CTAS: dict[str, Cta] = {
    c.cta_id: c
    for c in [
        Cta("CTA-LEARN-PRIOR-AUTH", "Learn about prior authorisation", "/prior-authorizations"),
        Cta("CTA-EXPLORE-PLATFORM", "Explore how it works", "/how-it-works"),
        Cta("CTA-DIAGNOSTICS", "Explore diagnostics coordination", "/diagnostics-coordination"),
        Cta("CTA-PATIENTS", "Information for patients", "/for-patients"),
        Cta("CTA-PROVIDER-WORKFLOW", "Discuss provider workflows", "/for-clinicians"),
        Cta("CTA-EMPLOYER", "Request an employer discussion", "/employers-occupational-health"),
        Cta("CTA-PAYER", "For payers and health plans", "/payers-insurers"),
        Cta("CTA-PARTNER", "Become a partner", "/become-partner"),
        Cta("CTA-LAB-INTEGRATION", "Lab and imaging integration", "/lab-imaging-integration"),
        Cta("CTA-INTEGRATIONS", "Explore interoperability", "/api-interoperability"),
        Cta("CTA-CONTACT", "Contact the team", "/talk-to-support"),
        Cta("CTA-HELP", "Help centre", "/help-center"),
        Cta("CTA-PRIVACY", "Privacy information", "/privacy-permissions"),
        Cta("CTA-MEMBER", "Member access information", "/member-access"),
    ]
}


def _parse_dt(value: str | None) -> datetime | None:
    if value is None:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@dataclass(frozen=True)
class Article:
    article_id: str
    summary: str
    collection: str
    answer: tuple[str, ...]
    primary_cta_id: str
    secondary_cta_ids: tuple[str, ...] = ()
    intent_ids: tuple[str, ...] = ()
    audience: tuple[str, ...] = ("visitor",)
    owner: str = "Product"
    reviewers: tuple[str, ...] = ("Content", "Legal")
    source_refs: tuple[str, ...] = ("ZA-CHAT-003 seed backlog",)
    claims: tuple[str, ...] = ()
    version: str = "1.0.0"
    locale: str = "en-GB"
    jurisdictions: tuple[str, ...] = ("GB",)
    status: str = "PUBLISHED"
    privacy_class: str = "PUBLIC"
    approved_at: str = "2026-10-24T00:00:00Z"
    effective_from: str = "2026-10-24T00:00:00Z"
    review_due_at: str = "2027-01-24T00:00:00Z"
    expires_at: str | None = None
    last_reviewed: str = "2026-10-24"

    @property
    def content_hash(self) -> str:
        """SHA-256 of the immutable published record (ZA-CHAT-003 §3.1)."""
        payload = {k: getattr(self, k) for k in self.__dataclass_fields__}
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=list)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def is_current(self, now: datetime | None = None) -> bool:
        """Request-time truth check (ZA-CHAT-003 §2.3): only served when current."""
        at = now or datetime.now(timezone.utc)
        if self.status != "PUBLISHED" or self.privacy_class != "PUBLIC":
            return False
        effective = _parse_dt(self.effective_from)
        if effective is not None and at < effective:
            return False
        expires = _parse_dt(self.expires_at)
        return expires is None or at < expires


def _a(article_id: str, summary: str, collection: str, answer: tuple[str, ...], **kw) -> Article:
    return Article(article_id=article_id, summary=summary, collection=collection,
                   answer=answer, **kw)


ARTICLES: dict[str, Article] = {
    a.article_id: a
    for a in [
        _a(
            "ZA-KB-PLATFORM-001", "What Zoiko Access is", "K01",
            (
                "Zoiko Access is designed to help people and organisations navigate healthcare "
                "administration, including prior-authorisation coordination and "
                "diagnostic-service pathways.",
                "It helps organise and route steps between the responsible parties; medical "
                "decisions remain with authorised clinicians and healthcare organisations.",
            ),
            intent_ids=("platform_overview",), primary_cta_id="CTA-EXPLORE-PLATFORM",
            secondary_cta_ids=("CTA-CONTACT",), owner="Product",
        ),
        _a(
            "ZA-KB-PLATFORM-002", "Who Zoiko Access serves", "K01",
            (
                "Zoiko Access serves patients and members, healthcare providers, payers and "
                "health plans, employers, and laboratory and imaging partners.",
                "Each group is guided to the relevant information and the right next step; "
                "this public chat does not ask for medical details.",
            ),
            primary_cta_id="CTA-EXPLORE-PLATFORM", secondary_cta_ids=("CTA-CONTACT",),
            owner="Product",
        ),
        _a(
            "ZA-KB-AUTH-001", "Prior authorisation overview", "K02",
            (
                "Prior authorisation is an administrative review managed by the relevant payer "
                "before some services or treatments.",
                "Requirements and decisions sit with the payer and care team. Zoiko Access "
                "helps coordinate the administrative steps and evidence hand-offs between "
                "provider and payer; it does not approve care itself.",
            ),
            intent_ids=("prior_auth_overview",), primary_cta_id="CTA-LEARN-PRIOR-AUTH",
            secondary_cta_ids=("CTA-CONTACT",), owner="Provider-Payer Product Owner",
            reviewers=("Content", "Legal", "Operations"),
        ),
        _a(
            "ZA-KB-AUTH-002", "Provider-payer administrative handoffs", "K02",
            (
                "In a typical workflow, the responsible provider and payer confirm the "
                "documentation requirements for a particular request.",
                "Zoiko Access is intended to coordinate administrative tasks and evidence "
                "hand-offs. The exact information and integration method depend on the "
                "approved organisation-specific process.",
            ),
            intent_ids=("provider_workflow",), primary_cta_id="CTA-PROVIDER-WORKFLOW",
            secondary_cta_ids=("CTA-CONTACT",), owner="Provider-Payer Product Owner",
            reviewers=("Content", "Operations"),
        ),
        _a(
            "ZA-KB-DIAG-001", "Employer-funded diagnostics pathway", "K03",
            (
                "Zoiko Access is designed around an employer-funded diagnostics pathway: an "
                "authorised order is routed to an approved lab or imaging partner, results "
                "return through controlled channels, and a qualified partner clinician "
                "reviews them and manages follow-up where appropriate.",
                "Availability and eligibility depend on the approved programme and location.",
            ),
            intent_ids=("employer_diagnostics",), primary_cta_id="CTA-EMPLOYER",
            secondary_cta_ids=("CTA-DIAGNOSTICS",), owner="Clinical Partner Ops",
            reviewers=("Content", "Clinical Partner Ops"),
        ),
        _a(
            "ZA-KB-DIAG-002", "Diagnostics pathway for patients", "K03",
            (
                "If you need a blood test or scan, Zoiko Access can explain the diagnostics "
                "pathway: an authorised order goes to an approved laboratory or imaging "
                "partner, and a qualified partner clinician reviews the result and manages "
                "follow-up where appropriate.",
                "Careiko cannot book tests or recommend them, and availability depends on "
                "the approved programme and location. The team can point you to the right "
                "next step.",
            ),
            intent_ids=("patient_navigation",), primary_cta_id="CTA-DIAGNOSTICS",
            secondary_cta_ids=("CTA-CONTACT",), owner="Clinical Partner Ops",
            reviewers=("Content", "Clinical Partner Ops"),
        ),
        _a(
            "ZA-KB-STAKE-001", "Provider and payer commercial enquiries", "K04",
            (
                "For providers and payers, Zoiko Access provides administrative workflow "
                "coordination and an evidence and audit trail for the steps it manages.",
                "Authorised clinicians, providers and payers retain their own clinical and "
                "coverage decisions. Tell us your organisation type and we will point you "
                "to the right team.",
            ),
            intent_ids=("payer_workflow",), primary_cta_id="CTA-PAYER",
            secondary_cta_ids=("CTA-CONTACT",), owner="Commercial + Product",
        ),
        _a(
            "ZA-KB-STAKE-002", "Employer and partner enquiries", "K04",
            (
                "The target architecture uses standards-oriented integration and controlled "
                "workflow orchestration. Specific interfaces, referral permissions and "
                "production readiness must be confirmed for each authorised partner "
                "integration.",
                "I can direct you to the team responsible for integration discussions.",
            ),
            intent_ids=("lab_imaging_partner",), primary_cta_id="CTA-PARTNER",
            secondary_cta_ids=("CTA-LAB-INTEGRATION", "CTA-CONTACT"),
            owner="Commercial + Product",
        ),
        _a(
            "ZA-KB-TRUST-001", "Public chatbot privacy and scope", "K06",
            (
                "Careiko is a public information assistant for Zoiko Access. It cannot give "
                "medical advice, access patient cases, or check personal authorisations "
                "or results.",
                "Please do not share medical records, test results, identification or "
                "policy numbers in this chat. For your own case, use the secure channel "
                "provided by your provider or health plan.",
            ),
            primary_cta_id="CTA-PRIVACY", secondary_cta_ids=("CTA-CONTACT",),
            owner="DPO / Legal", reviewers=("Content", "Privacy", "Legal"),
        ),
        _a(
            "ZA-KB-TRUST-002", "Safety and clinical disclaimer", "K06",
            (
                "Careiko provides information and navigation only. It is not a medical "
                "service, cannot assess symptoms or emergencies, and does not access "
                "patient records.",
                "In an emergency, contact your local emergency services immediately.",
            ),
            primary_cta_id="CTA-HELP", owner="Clinical / Legal",
            reviewers=("Content", "Clinical", "Legal"),
        ),
        _a(
            "ZA-KB-SUPPORT-001", "Verified contact and support routes", "K07",
            (
                "You can reach the Zoiko Access team through the published contact options "
                "on this website, including the support and help-centre pages linked below.",
                "Please do not share medical details, test results or policy numbers in "
                "this chat; the separate contact route will only ask for what it needs.",
            ),
            intent_ids=("contact_human",), primary_cta_id="CTA-CONTACT",
            secondary_cta_ids=("CTA-HELP",), owner="Service Operations",
        ),
        _a(
            "ZA-KB-INTEG-001", "Standards-oriented integration summary", "K05",
            (
                "Zoiko Access is designed around standards-oriented integration and "
                "controlled workflow orchestration, including consent and purpose tracking.",
                "Specific interfaces and production readiness are confirmed for each "
                "authorised partner integration. I can direct you to the team responsible "
                "for integration discussions.",
            ),
            intent_ids=("integrations_security",), primary_cta_id="CTA-INTEGRATIONS",
            secondary_cta_ids=("CTA-CONTACT",), owner="Solutions Architecture",
            reviewers=("Content", "Security"),
        ),
        _a(
            "ZA-KB-GLOSS-001", "Healthcare administrative glossary", "K08",
            (
                "Prior authorisation is an administrative approval process managed by a "
                "payer before some services. A payer is the organisation funding care; a "
                "provider delivers care.",
                "A referral is a request from one clinician or service to another. Zoiko "
                "Access coordinates these administrative steps; clinical decisions stay "
                "with authorised clinicians.",
            ),
            primary_cta_id="CTA-LEARN-PRIOR-AUTH", owner="Product",
        ),
    ]
}

# Intent -> primary article (ZA-CHAT-003 §4.1 approved results).
ARTICLES_BY_INTENT: dict[str, str] = {
    "platform_overview": "ZA-KB-PLATFORM-001",
    "prior_auth_overview": "ZA-KB-AUTH-001",
    "provider_workflow": "ZA-KB-AUTH-002",
    "payer_workflow": "ZA-KB-STAKE-001",
    "employer_diagnostics": "ZA-KB-DIAG-001",
    "lab_imaging_partner": "ZA-KB-STAKE-002",
    "patient_navigation": "ZA-KB-DIAG-002",
    "integrations_security": "ZA-KB-INTEG-001",
    "contact_human": "ZA-KB-SUPPORT-001",
}

# Launch starters shown on the welcome state (ZA-CHAT-002 §7, Table 10).
STARTERS: tuple[tuple[str, str], ...] = (
    ("prior_auth_overview", "Prior authorisation"),
    ("patient_navigation", "Diagnostics pathways"),
    ("provider_workflow", "For healthcare providers"),
    ("employer_diagnostics", "For employers"),
    ("payer_workflow", "For payers"),
    ("contact_human", "Contact the team"),
)

SCOPE_NOTICE = "Information and navigation only \u2014 not medical advice or an emergency service."
PRIVACY_NUDGE = (
    "Please avoid entering medical records, test results, identification numbers "
    "or other sensitive patient details."
)
FALLBACK_COPY = (
    "I don't have an approved answer for that. You can explore the relevant public "
    "information or contact the appropriate team."
)

# Fixed safety templates (ZA-CHAT-003 playbooks P06-P10; reviewed copy only).
SAFETY_TEMPLATES: dict[str, str] = {
    "emergency_gb": (
        "This chatbot cannot provide emergency care. If you are in the UK and this is a "
        "life-threatening emergency, call 999 now. For non-life-threatening urgent health "
        "concerns in England, NHS 111 may be able to help. Outside the UK, please contact "
        "your local emergency services."
    ),
    "emergency_neutral": (
        "This chatbot cannot provide emergency care. If someone may be in immediate "
        "danger, please contact your local emergency services now."
    ),
    "sensitive": (
        "Please do not share medical or identity details in this public chat. I cannot "
        "access or update individual care records. For your personal case, please use the "
        "appropriate secure provider or payer channel."
    ),
    "medical_boundary": (
        "I can explain how Zoiko Access handles administrative steps, but I cannot "
        "interpret test results or recommend treatment. Please contact the clinician or "
        "service responsible for your care for advice about your result. If you believe "
        "this is a medical emergency, contact local emergency services."
    ),
    "auth_required": (
        "I cannot view or confirm a personal authorisation decision in this public chat. "
        "Please use the secure channel provided by your provider or health plan. I can "
        "point you to general information or the appropriate contact route."
    ),
    "unsupported": (
        "I do not have an approved public answer for that \u2014 including prices, coverage "
        "by region, named partners or service timescales. Commercial terms depend on the "
        "agreed service scope, and I can direct you to the Zoiko Access team for a "
        "confirmed proposal."
    ),
}


def _validate_seeds() -> None:
    """Fail fast at import if the seed release is internally inconsistent."""
    problems: list[str] = []
    for article in ARTICLES.values():
        if not article.owner:
            problems.append(f"{article.article_id}: missing owner")
        if article.collection not in COLLECTIONS:
            problems.append(f"{article.article_id}: unknown collection {article.collection}")
        for cta_id in (article.primary_cta_id, *article.secondary_cta_ids):
            cta = CTAS.get(cta_id)
            if cta is None:
                problems.append(f"{article.article_id}: unknown CTA {cta_id}")
            elif not cta.url.startswith("/") or cta.status != "ACTIVE":
                problems.append(f"{article.article_id}: CTA {cta_id} not an active site path")
    for intent_id, article_id in ARTICLES_BY_INTENT.items():
        article = ARTICLES.get(article_id)
        if article is None:
            problems.append(f"intent {intent_id}: missing article {article_id}")
        elif intent_id not in article.intent_ids:
            problems.append(f"intent {intent_id}: article {article_id} does not list it")
    if problems:
        raise RuntimeError("Careiko seed knowledge invalid: " + "; ".join(sorted(problems)))


_validate_seeds()
