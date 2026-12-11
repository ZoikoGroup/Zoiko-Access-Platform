"""Synthetic patients and example FHIR messages for a partner developer's sandbox (DEV-329).

Everything here is made up and fixed. Nothing is stored and nothing is read from the database, so
no real person can ever appear. Every synthetic patient says so in its id and its name, and each
birth date is in the far past or far future of a real patient list (1900 or 2099), so a synthetic
record can never be mistaken for, or matched to, a real one (the identity matching rules ignore
neither, but a clinic never holds these people).

The examples are built with the same code Zoiko uses for real messages and pass the same UK Core
checks (foundation/fhir.py), so what works here works in the clinic's intake.
"""

from __future__ import annotations

from typing import Any

from . import fhir

PREFIX = "synthetic-"

# Scenarios a developer needs to try: a normal, an abnormal, a critical result, a correction, and a
# message that must be held. Names are plainly not real.
PATIENTS: tuple[dict[str, str], ...] = (
    {"id": "synthetic-001", "name": "Synthetic Testpatient Alpha", "birth_date": "1900-01-01",
     "scenario": "normal"},
    {"id": "synthetic-002", "name": "Synthetic Testpatient Bravo", "birth_date": "1900-02-02",
     "scenario": "abnormal"},
    {"id": "synthetic-003", "name": "Synthetic Testpatient Charlie", "birth_date": "1900-03-03",
     "scenario": "critical"},
    {"id": "synthetic-004", "name": "Synthetic Testpatient Delta", "birth_date": "2099-04-04",
     "scenario": "corrected"},
    {"id": "synthetic-005", "name": "Synthetic Testpatient Echo", "birth_date": "2099-05-05",
     "scenario": "held"},
)

TESTS = {
    "26604007": "Full blood count",
    "27171005": "Urinalysis",
}

_INTERPRETATION = "http://terminology.hl7.org/CodeSystem/v3-ObservationInterpretation"
_RESULT = {
    "normal": ("N", "final", "All values within the reference range."),
    "abnormal": ("A", "final", "Haemoglobin below the reference range."),
    "critical": ("AA", "final", "Potassium far above the reference range."),
    "corrected": ("N", "corrected", "Corrected: the earlier value came from another sample."),
}


def _order_ref(patient: dict[str, str]) -> str:
    return f"{patient['id']}-order"


def example_order(patient: dict[str, str], code: str = "26604007") -> dict[str, Any]:
    """The ServiceRequest Zoiko would send for this synthetic patient."""
    return fhir.service_request(
        request_ref=_order_ref(patient),
        order_no=f"SYN-{patient['id'][-3:]}",
        kind="lab_order",
        urgency="urgent" if patient["scenario"] == "critical" else "routine",
        snomed_code=code,
        label=TESTS[code],
        authored_on="2026-01-01T09:00:00Z",
    )


def example_report(patient: dict[str, str], code: str = "26604007") -> dict[str, Any]:
    """The DiagnosticReport a lab would send back. The "held" scenario is deliberately coded only
    in a local system, with no SNOMED CT code, so it shows a message the intake holds."""
    scenario = patient["scenario"]
    flag, status, text = _RESULT.get(scenario, _RESULT["normal"])
    coding = (
        [{"system": "http://example.org/local-lab-codes", "code": "FBC-01"}]
        if scenario == "held"
        else [{"system": fhir.SNOMED, "code": code}]
    )
    return {
        "resourceType": "DiagnosticReport",
        "id": f"{patient['id']}-report",
        "category": [fhir.LAB_REPORT_CATEGORY],
        "status": status,
        "code": {"coding": coding},
        "subject": {"reference": f"Patient/{_order_ref(patient)}"},
        "basedOn": [{"reference": f"ServiceRequest/{_order_ref(patient)}"}],
        "conclusion": text,
        "conclusionCode": [{"coding": [{"system": _INTERPRETATION, "code": flag}]}],
    }


def sandbox() -> list[dict[str, Any]]:
    """Every synthetic patient with its example order and report, and what the intake would say."""
    out = []
    for p in PATIENTS:
        report = example_report(p)
        out.append(
            {
                **p,
                "order": example_order(p),
                "report": report,
                "expect": "held" if fhir.validate(report, profile=fhir.UK_CORE) else "accepted",
            }
        )
    return out


def check(resource: Any) -> dict[str, Any]:
    """Check a developer's own resource against the same rules as the intake. Nothing is kept.
    Says whether it would be accepted or held, and why."""
    issues = fhir.validate(resource, profile=fhir.UK_CORE)
    return {
        "result": "held" if issues else "accepted",
        "issues": [{"path": i.path, "code": i.code, "text": i.text} for i in issues],
    }


# ------------------------------------------------------------------ UK Core conformance (A9)
# The official profiles each kind of message is checked against with the HL7 FHIR validator
# (scripts/ukcore_conformance.py), from the pinned package fhir.UK_CORE_PACKAGE. A Bundle has no
# UK Core profile of its own: it is checked against base FHIR R4, its entries against theirs.
_UKCORE = "https://fhir.hl7.org.uk/StructureDefinition/"
CONFORMANCE_PROFILES = {
    "ServiceRequest": _UKCORE + "UKCore-ServiceRequest",
    "DiagnosticReport": _UKCORE + "UKCore-DiagnosticReport-Lab",
    "Observation": _UKCORE + "UKCore-Observation-Lab",
    "Bundle": None,
    "Provenance": None,       # Zoiko only sends these (DEV-605); checked against base FHIR R4
}
# Kinds Zoiko builds for others and never takes in, so its intake checker does not accept them.
SENT_ONLY = {"Provenance"}


def _value(oid: str, subject: str, value: float, flag: str, low: float, high: float,
           unit: str = "g/L") -> dict[str, Any]:
    return {
        "resourceType": "Observation",
        "id": oid,
        "category": [fhir.LAB_VALUE_CATEGORY],
        "status": "final",
        "code": {"coding": [{"system": fhir.SNOMED, "code": "26604007"}], "text": "Haemoglobin"},
        "subject": {"reference": subject},
        "valueQuantity": {"value": value, "unit": unit, "system": "http://unitsofmeasure.org",
                          "code": unit},
        "referenceRange": [{"low": {"value": low, "unit": unit, "system": "http://unitsofmeasure.org",
                                    "code": unit},
                            "high": {"value": high, "unit": unit, "system": "http://unitsofmeasure.org",
                                     "code": unit}}],
        "interpretation": [{"coding": [{"system": _INTERPRETATION, "code": flag}]}],
    }


def conformance_samples() -> list[tuple[str, dict[str, Any]]]:
    """Every kind of FHIR message Zoiko sends or accepts, as (name, resource), built with the code
    real messages use. Each passes Zoiko's own UK Core checks; the conformance script then checks
    them against the published UK Core package, so a rule Zoiko got wrong shows up."""
    out: list[tuple[str, dict[str, Any]]] = []
    for p in PATIENTS:
        out.append((f"order-{p['scenario']}", example_order(p)))
        if p["scenario"] != "held":                      # the held one is meant to fail
            out.append((f"report-{p['scenario']}", example_report(p)))
    alpha = PATIENTS[0]
    subject = f"Patient/{_order_ref(alpha)}"
    values = [_value("synthetic-001-v1", subject, 128, "N", 115, 165),
              _value("synthetic-001-v2", subject, 98, "L", 115, 165)]
    out += [(f"value-{v['id'][-2:]}", v) for v in values]
    report = {**example_report(alpha), "id": "synthetic-001-report-values",
              "result": [{"reference": f"Observation/{v['id']}"} for v in values]}
    out.append(("bundle-report-with-values",
                {**fhir.collection(report, values), "id": "synthetic-001-bundle"}))
    # A correction's provenance (DEV-605): version 2 of a report, from its source message, revising
    # version 1. The delivery id and digest are made up.
    out.append(("provenance-correction", fhir.provenance(
        "synthetic-001-request", 2, recorded="2026-12-11T09:30:00+00:00",
        source_name="Synthetic Lab", via="fhir", delivery_id="synthetic-delivery-0002",
        digest="0" * 64, issued="2026-12-11T09:00:00+00:00")))
    return out


# Each breaks ONE rule the published profile itself enforces (a required element, a required
# value set, a fixed category, a Bundle entry's fullUrl). Zoiko's checker must hold every one
# (tests/test_ukcore_conformance.py) and the official validator must report an error on every one
# (scripts/ukcore_conformance.py), so the two are shown to agree on what a profile refuses
# (GHE-13 T-25, DEV-602). (name, resource, the element that is wrong)
def nonconformance_samples() -> list[tuple[str, dict[str, Any], str]]:
    good = dict(conformance_samples())
    order, report = good["order-normal"], good["report-normal"]
    value = good["value-v1"]
    bundle = good["bundle-report-with-values"]

    def without(r: dict[str, Any], name: str) -> dict[str, Any]:
        return {k: v for k, v in r.items() if k != name}

    def bad_flag(r: dict[str, Any]) -> dict[str, Any]:
        return {**r, "interpretation": [{"coding": [{"system": _INTERPRETATION, "code": "CRIT"}]}]}

    unnamed = {**bundle, "entry": [{"resource": e["resource"]} for e in bundle["entry"]]}
    return [
        ("broken-order-no-status", without(order, "status"), "status"),
        ("broken-order-no-intent", without(order, "intent"), "intent"),
        ("broken-order-no-subject", without(order, "subject"), "subject"),
        ("broken-order-bad-intent", {**order, "intent": "wish"}, "intent"),
        ("broken-report-no-status", without(report, "status"), "status"),
        ("broken-report-no-code", without(report, "code"), "code"),
        ("broken-report-no-subject", without(report, "subject"), "subject"),
        ("broken-report-no-category", without(report, "category"), "category"),
        ("broken-report-bad-status", {**report, "status": "done"}, "status"),
        ("broken-value-no-status", without(value, "status"), "status"),
        ("broken-value-no-code", without(value, "code"), "code"),
        ("broken-value-no-category", without(value, "category"), "category"),
        ("broken-value-bad-status", {**value, "status": "complete"}, "status"),
        ("broken-value-bad-flag", bad_flag(value), "interpretation"),
        ("broken-bundle-no-full-url", unnamed, "entry"),
    ]
