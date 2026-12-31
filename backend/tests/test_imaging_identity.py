# ruff: noqa: F811  (a pytest fixture imported from test_exchange is named as an argument)
"""GHE-13 T-28 (DEV-774): imaging evidence is filed by identity only. DICOM UIDs must be well
formed, one study belongs to one order, a series never moves between studies, and a new version is
newer, keeps every series and never overwrites one already filed. What fails is held, with the
reason, and nothing is filed."""
import json
from typing import cast

import pytest

from foundation import dicom, fhir
from foundation.cell_context import tenant_transaction
from modules.integration.models import ImagingEvidence
from tests.test_exchange import (
    _fhir_partner,
    accepted,
    world,  # noqa: F401 - a fixture
)
from tests.test_fhir_api import send_fhir

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]
STUDY = "1.2.840.113619.2.55.3.604688119.971.1234567890.1"


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


def study(order, study_uid=STUDY, version=None, series=None, rid="is-1", **over):
    uids = series if series is not None else [f"{study_uid}.1", f"{study_uid}.2"]
    ident = [{"system": dicom.STUDY_SYSTEM, "value": study_uid}]
    if version is not None:
        ident.append({"system": dicom.VERSION_SYSTEM, "value": str(version)})
    data = {
        "resourceType": "ImagingStudy", "id": rid, "status": "available", "identifier": ident,
        "subject": {"reference": f"Patient/{fhir.to_fhir_id(order)}"},
        "basedOn": [{"reference": f"ServiceRequest/{fhir.to_fhir_id(order)}"}],
        "numberOfSeries": len(uids),
        "series": [{"uid": u, "number": i + 1} for i, u in enumerate(uids)],
        **over,
    }
    return json.dumps({k: v for k, v in data.items() if v is not None}).encode()


def setup(world):
    _, clinic, lab = world
    return clinic, lab, _fhir_partner(world), accepted(clinic, lab)


def held(clinic):
    return clinic.get("staff/fhir/quarantine?state=held", subject="boss").json()["items"]


def filed(clinic):
    with tenant_transaction(clinic.clinic.ctx):
        return list(ImagingEvidence.objects.order_by("version").values_list(
            "study_uid", "version", "state"))


# ------------------------------------------------------------------ the pure rules
@pytest.mark.parametrize(("uid", "ok"), [
    ("1.2.840.113619.2.55.3", True), ("0.1", True), ("1.2.0.3", True), ("2.25.123456789", True),
    ("1.02.3", False), ("1", False), ("1.2.", False), (".1.2", False), ("1..2", False),
    ("a.b.c", False), ("1.2 .3", False), ("1." + "2" * 70, False), ("", False), (None, False),
])
def test_a_uid_is_digits_and_dots_without_leading_zeros(uid, ok):
    assert dicom.valid_uid(uid) is ok


def test_the_identity_rules_name_what_is_wrong():
    base = {"identifier": [{"system": dicom.STUDY_SYSTEM, "value": "1.2.3"}],
            "series": [{"uid": "1.2.3.1"}], "numberOfSeries": 1}
    assert dicom.problems(base) == []
    twice = {**base, "series": [{"uid": "1.2.3.1"}, {"uid": "1.2.3.1"}], "numberOfSeries": 2}
    assert [p for p, _ in dicom.problems(twice)] == ["series"]
    same = {**base, "series": [{"uid": "1.2.3"}]}
    assert "same UID as its study" in dicom.problems(same)[0][1]
    assert dicom.problems({**base, "numberOfSeries": 3})[0][0] == "numberOfSeries"
    identifiers = cast(list[dict[str, str]], base["identifier"])
    zero = {**base, "identifier": [*identifiers, {"system": dicom.VERSION_SYSTEM, "value": "0"}]}
    assert "whole number" in dicom.problems(zero)[0][1]
    assert dicom.version_of(base) == 1


# ------------------------------------------------------------------ filing and listing
def test_a_well_formed_study_for_an_open_order_is_filed_once_and_listed(world):
    clinic, _, sender, order = setup(world)
    r = send_fhir(sender, study(order), "fhir-img-0001")
    assert r.status_code == 202 and r.json()["quarantined"] is False, r.content
    assert r.json()["version"] == 1 and r.json()["state"] == "current"
    again = send_fhir(sender, study(order), "fhir-img-0002")
    assert again.json()["duplicate"] is True
    assert filed(clinic) == [(STUDY, 1, "current")]
    (item,) = clinic.get(f"staff/fhir/imaging?request={order}", subject="boss").json()["items"]
    assert item["study_uid"] == STUDY and item["series"] == 2 and item["state"] == "current"
    assert clinic.get("staff/fhir/imaging", subject="ops").status_code == 403


def test_a_badly_formed_uid_or_extra_content_is_held_and_nothing_is_filed(world):
    clinic, _, sender, order = setup(world)
    bad = send_fhir(sender, study(order, study_uid="1.02.3", series=["1.02.3.1"]),
                    "fhir-img-0003").json()
    assert bad["quarantined"] is True
    described = json.loads(study(order))
    described["series"][0]["description"] = "CT head, John Smith"
    text = send_fhir(sender, json.dumps(described).encode(), "fhir-img-0004").json()
    assert text["quarantined"] is True
    assert filed(clinic) == []
    assert len(held(clinic)) == 2


def test_a_study_cannot_be_filed_under_two_orders(world):
    clinic, lab, sender, order = setup(world)
    send_fhir(sender, study(order), "fhir-img-0005")
    other = accepted(clinic, lab)
    r = send_fhir(sender, study(other, rid="is-2"), "fhir-img-0006").json()
    assert r["error"] == "study_in_another_order"
    assert filed(clinic) == [(STUDY, 1, "current")]


def test_a_series_never_moves_to_another_study(world):
    clinic, _, sender, order = setup(world)
    send_fhir(sender, study(order), "fhir-img-0007")
    r = send_fhir(sender, study(order, study_uid="1.2.840.99.1", series=[f"{STUDY}.1"],
                                rid="is-3"), "fhir-img-0008").json()
    assert r["error"] == "series_in_another_study"


# ------------------------------------------------------------------ versions
def test_a_newer_version_replaces_the_current_one_and_keeps_the_old_as_superseded(world):
    clinic, _, sender, order = setup(world)
    send_fhir(sender, study(order, version=1), "fhir-img-0009")
    three = [f"{STUDY}.1", f"{STUDY}.2", f"{STUDY}.3"]
    r = send_fhir(sender, study(order, version=2, series=three), "fhir-img-0010").json()
    assert r["quarantined"] is False and r["version"] == 2
    assert filed(clinic) == [(STUDY, 1, "superseded"), (STUDY, 2, "current")]


def test_an_older_or_conflicting_version_is_held_and_never_overwrites(world):
    clinic, _, sender, order = setup(world)
    send_fhir(sender, study(order, version=2), "fhir-img-0011")
    older = send_fhir(sender, study(order, version=1), "fhir-img-0012").json()
    assert older["error"] == "older_version"
    different = send_fhir(sender, study(order, version=2, series=[f"{STUDY}.1"]),
                          "fhir-img-0013").json()
    assert different["error"] == "version_conflict"
    assert filed(clinic) == [(STUDY, 2, "current")]


def test_a_newer_version_cannot_drop_a_series_that_was_filed(world):
    clinic, _, sender, order = setup(world)
    send_fhir(sender, study(order, version=1), "fhir-img-0014")
    r = send_fhir(sender, study(order, version=2, series=[f"{STUDY}.1"]),
                  "fhir-img-0015").json()
    assert r["error"] == "series_removed"
    assert filed(clinic) == [(STUDY, 1, "current")]


# ------------------------------------------------------------------ the order it belongs to
def test_a_study_that_lost_its_order_or_names_another_patient_is_held(world):
    clinic, lab, sender, order = setup(world)
    lost = send_fhir(sender, study(order, basedOn=None), "fhir-img-0016").json()
    assert lost["quarantined"] is True   # no order named: refused when read, never filed
    unknown = send_fhir(sender, study("AAAAAAAAAAAAAAAAAAAAAA", rid="is-9"),
                        "fhir-img-0017").json()
    assert unknown["error"] == "correlation_lost"
    other = accepted(clinic, lab)
    crossed = study(order, rid="is-8", subject={"reference": f"Patient/{fhir.to_fhir_id(other)}"})
    assert send_fhir(sender, crossed, "fhir-img-0018").json()["error"] == "wrong_patient"
    assert filed(clinic) == []


def test_a_withdrawn_study_waits_for_a_person(world):
    clinic, _, sender, order = setup(world)
    r = send_fhir(sender, study(order, status="entered-in-error"), "fhir-img-0019").json()
    assert r["error"] == "withdrawn" and filed(clinic) == []
