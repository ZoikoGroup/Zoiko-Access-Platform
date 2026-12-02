"""The UK Core conformance examples (A9): every kind of FHIR message Zoiko sends or accepts, made
by the code real messages use. Zoiko's own checks must accept each one; the official HL7 validator
then checks them against the published UK Core package in CI (scripts/ukcore_conformance.py)."""
from foundation import fhir, synthetic


def test_every_example_passes_zoikos_own_uk_core_checks():
    samples = synthetic.conformance_samples()
    assert samples
    for name, resource in samples:
        assert fhir.validate(resource, profile=fhir.UK_CORE) == [], name


def test_every_kind_zoiko_handles_is_covered_and_has_a_profile_choice():
    kinds = {r["resourceType"] for _, r in synthetic.conformance_samples()}
    assert kinds == {"ServiceRequest", "DiagnosticReport", "Observation", "Bundle"}
    assert set(synthetic.CONFORMANCE_PROFILES) == kinds


def test_names_are_unique_and_nothing_real_appears():
    samples = synthetic.conformance_samples()
    names = [n for n, _ in samples]
    assert len(names) == len(set(names))
    for _, r in samples:
        assert fhir.NHS_NUMBER_SYSTEM not in str(r)
