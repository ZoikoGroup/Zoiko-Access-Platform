"""The UK Core conformance examples (A9): every kind of FHIR message Zoiko sends or accepts, made
by the code real messages use. Zoiko's own checks must accept each one; the official HL7 validator
then checks them against the published UK Core package in CI (scripts/ukcore_conformance.py)."""
from foundation import fhir, synthetic


def test_every_example_passes_zoikos_own_uk_core_checks():
    samples = synthetic.conformance_samples()
    assert samples
    for name, resource in samples:
        if resource["resourceType"] in synthetic.SENT_ONLY:
            continue                         # built by Zoiko for others, never taken in
        assert fhir.validate(resource, profile=fhir.UK_CORE) == [], name


def test_every_kind_zoiko_handles_is_covered_and_has_a_profile_choice():
    kinds = {r["resourceType"] for _, r in synthetic.conformance_samples()}
    assert kinds == {"ServiceRequest", "DiagnosticReport", "Observation", "Bundle", "Provenance"}
    assert set(synthetic.CONFORMANCE_PROFILES) == kinds


def test_names_are_unique_and_nothing_real_appears():
    samples = synthetic.conformance_samples()
    names = [n for n, _ in samples]
    assert len(names) == len(set(names))
    for _, r in samples:
        assert fhir.NHS_NUMBER_SYSTEM not in str(r)


def test_every_broken_example_is_held_by_zoiko_at_the_element_it_breaks():
    """T-25 (DEV-602): each breaks one rule the published profile enforces; CI checks that the
    official validator refuses each one too, so Zoiko and the profile agree on what is refused."""
    broken = synthetic.nonconformance_samples()
    assert len({n for n, _, _ in broken}) == len(broken) >= 15
    for name, resource, element in broken:
        issues = fhir.validate(resource, profile=fhir.UK_CORE)
        assert issues, name
        assert all(i.path.split("[")[0].split(".")[0] == element for i in issues), (name, issues)


def test_the_broken_examples_cover_every_kind_with_a_profile():
    kinds = {r["resourceType"] for _, r, _ in synthetic.nonconformance_samples()}
    assert kinds == set(synthetic.CONFORMANCE_PROFILES) - synthetic.SENT_ONLY
