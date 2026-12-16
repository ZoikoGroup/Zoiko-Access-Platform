"""Country capability packs (GHE-04; DEV-128): drafted and reviewed by Zoiko's own staff, bound to
a content fingerprint, approved by two different people. Nothing here makes a pack live."""
import datetime as dt
import json

import pytest

from foundation.cell_context import tenant_transaction
from foundation.errors import ZoikoError
from modules.evidence.models import AuditEvent
from modules.jurisdiction.manifest import fingerprint, normalize
from tests.test_api import API
from tests.test_platform import Platform

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True


@pytest.fixture
def world():
    w = Platform()
    w.staff("sam", "R11")          # author and support
    w.staff("tess", "R11")         # a second support officer
    w.staff("iyer", "R12")         # a safety officer
    w.staff("noor", "R12")         # a second safety officer
    from tests.test_readiness import approve_purposes
    approve_purposes(w)                      # a pack needs a stated purpose to be signed (DEV-612)
    return w


def call(w, method, path, body=None, who="sam"):
    headers = w.header(w.tenant_public_id, who)
    if method == "POST":
        return w.client.post(API + path, json.dumps(body or {}),
                             content_type="application/json", **headers)
    return w.client.get(API + path, **headers)


def full(days=30, **over):
    expires = (dt.date.today() + dt.timedelta(days=365)).isoformat()
    manifest = {
        "settings": {"data_request_days": days, "emergency_number": "112",
                     "default_language": "en-GB", "time_zone": "Europe/London"},
        "capabilities": {"provider_directory": True, "booking": True},
        "evidence": {"legal": "PROVIDED", "dpia": "PROVIDED", "cyber": "PROVIDED",
                     "clinical": "NOT_APPLICABLE_REVIEW_NEEDED"},
        "validity": {"expires_on": expires},
    }
    manifest.update(over)
    return manifest


def make(w, ref="gb-care-navigation", country="GB", manifest=None, who="sam",
         service="care_navigation"):
    r = call(w, "POST", "platform/packs",
             {"pack_ref": ref, "country": country, "service": service,
              "manifest": manifest if manifest is not None else full()}, who)
    assert r.status_code == 201, r.content
    return json.loads(r.content)["pack"]


def step(w, pack, name, who="sam", **body):
    return call(w, "POST", f"platform/packs/{pack['id']}/{name}", body, who)


def packs(w, who="sam"):
    r = call(w, "GET", "platform/packs", who=who)
    assert r.status_code == 200, r.content
    return json.loads(r.content)["packs"]


def to_review(w, **kw):
    pack = make(w, **kw)
    assert step(w, pack, "validate").status_code == 200
    assert step(w, pack, "submit").status_code == 200
    return pack


def status_of(w, pack):
    return next(p for p in packs(w) if p["id"] == pack["id"])["status"]


# ------------------------------------------------------------------ the content
def test_a_pack_for_another_schema_version_is_refused_and_version_1_changes_nothing(world):
    """GHE-04 AT-11."""
    assert normalize({**full(days=30), "schema_version": 1}) == normalize(full(days=30))
    for version in (2, 0, "1", True, None):
        with pytest.raises(ZoikoError) as refused:
            normalize({**full(days=30), "schema_version": version})
        assert list(refused.value.fields) == ["schema_version"], version


def test_a_draft_is_created_with_a_fingerprint_and_nothing_enabled_by_default(world):
    pack = make(world, manifest={})
    assert pack["status"] == "draft" and pack["revision"] == 1 and len(pack["content_hash"]) == 64
    assert not any(pack["manifest"]["capabilities"].values())
    assert pack["manifest"]["evidence"] == {"legal": "PENDING", "dpia": "PENDING",
                                            "cyber": "PENDING", "clinical": "PENDING"}


def test_the_fingerprint_changes_with_any_change_to_the_content(world):
    a = normalize(full(days=30))
    b = normalize(full(days=31))
    assert fingerprint("x", "GB", "s", 1, a) != fingerprint("x", "GB", "s", 1, b)
    again = fingerprint("x", "GB", "s", 1, normalize(full(days=30)))
    assert fingerprint("x", "GB", "s", 1, a) == again


@pytest.mark.parametrize("bad", [
    {"settings": {"data_request_days": 0}}, {"settings": {"data_request_days": 400}},
    {"settings": {"data_request_days": True}}, {"settings": {"data_request_days": "30"}},
    {"settings": {"emergency_number": "call us"}}, {"settings": {"time_zone": "Mars/Base"}},
    {"settings": {"default_language": "English"}}, {"settings": {"surprise": 1}},
    {"capabilities": {"teleport": True}},
    {"capabilities": {"booking": "yes"}}, {"evidence": {"legal": "DONE"}},
    {"evidence": {"tax": "PROVIDED"}}, {"validity": {"expires_on": "next year"}},
    {"unknown_section": {}},
])
def test_anything_unknown_is_refused_not_ignored(world, bad):
    r = call(world, "POST", "platform/packs", {
        "pack_ref": "gb-care", "country": "GB", "service": "care_navigation", "manifest": bad})
    assert r.status_code == 422


@pytest.mark.parametrize("name", ["diagnostics", "clinical_ai", "record_exchange"])
def test_the_three_later_capabilities_can_now_be_switched_on(world, name):
    """DEV-365: each now gates a real feature, so a pack may switch it on."""
    pack = make(world, manifest=full(capabilities={"booking": True, name: True}))
    assert pack["manifest"]["capabilities"][name] is True


@pytest.mark.parametrize("fields", [
    {"pack_ref": "GB care", "country": "GB"}, {"pack_ref": "gb-care", "country": "gb"},
    {"pack_ref": "gb-care", "country": "GBR"}, {"pack_ref": "x", "country": "GB"},
])
def test_the_name_and_the_country_code_must_be_well_formed(world, fields):
    r = call(world, "POST", "platform/packs",
             {"service": "care_navigation", "manifest": {}, **fields})
    assert r.status_code == 422


def test_a_name_can_be_used_once(world):
    make(world)
    r = call(world, "POST", "platform/packs", {
        "pack_ref": "gb-care-navigation", "country": "GB", "service": "care_navigation",
        "manifest": {}})
    assert r.status_code == 409


# ------------------------------------------------------------------ who may do what
def test_only_zoiko_support_can_start_a_pack_and_safety_can_only_read(world):
    body = {"pack_ref": "gb-care", "country": "GB", "service": "care_navigation", "manifest": {}}
    assert call(world, "POST", "platform/packs", body, "iyer").status_code == 403
    make(world)
    assert len(packs(world, "iyer")) == 1


def test_a_customers_staff_and_patients_cannot_see_packs(world):
    from tests.test_clinician import Practice
    p = Practice()
    make(world)
    assert p.get("platform/packs", subject="ops").status_code == 403
    assert p.get("platform/packs", subject="pat").status_code == 403


def test_a_draft_can_be_edited_and_the_fingerprint_follows(world):
    pack = make(world, manifest={})
    r = step(world, pack, "edit", manifest=full(days=45))
    edited = json.loads(r.content)["pack"]
    assert r.status_code == 200 and edited["content_hash"] != pack["content_hash"]
    assert edited["manifest"]["settings"]["data_request_days"] == 45


# ------------------------------------------------------------------ the review
def test_it_cannot_be_checked_while_anything_required_is_missing(world):
    pack = make(world, manifest=full(evidence={"legal": "PROVIDED", "dpia": "PENDING",
                                               "cyber": "PROVIDED", "clinical": "PENDING"},
                                     validity={"expires_on": None}))
    listed = next(p for p in packs(world) if p["id"] == pack["id"])
    assert set(listed["missing"]) == {"evidence.dpia", "evidence.clinical", "validity.expires_on"}
    assert step(world, pack, "validate").status_code == 422
    assert status_of(world, pack) == "draft"


def test_the_steps_must_be_taken_in_order(world):
    pack = make(world)
    assert step(world, pack, "submit").status_code == 409                # not checked yet
    assert step(world, pack, "approve-legal", "tess").status_code == 409  # not with the reviewers
    step(world, pack, "validate")
    assert step(world, pack, "validate").status_code == 409
    assert step(world, pack, "approve-clinical", "iyer").status_code == 409
    assert step(world, pack, "edit", manifest=full()).status_code == 409  # no longer a draft


def test_two_different_people_approve_and_only_then_it_is_signed(world):
    pack = to_review(world)
    assert step(world, pack, "approve-legal", "tess").status_code == 200
    assert status_of(world, pack) == "expert_review"
    r = step(world, pack, "approve-clinical", "iyer")
    signed = json.loads(r.content)["pack"]
    assert signed["status"] == "signed" and set(signed["approvals"]) == {"legal", "clinical"}


def test_nobody_approves_their_own_work(world):
    pack = to_review(world)
    assert step(world, pack, "approve-legal", "sam").status_code == 403    # the author
    assert status_of(world, pack) == "expert_review"


def test_each_approval_needs_the_right_kind_of_staff(world):
    pack = to_review(world)
    assert step(world, pack, "approve-legal", "iyer").status_code == 403     # safety, not support
    assert step(world, pack, "approve-clinical", "tess").status_code == 403  # support, not safety
    assert step(world, pack, "approve-sideways", "tess").status_code == 404


def test_repeating_an_approval_changes_nothing(world):
    pack = to_review(world)
    assert step(world, pack, "approve-legal", "tess").status_code == 200
    assert step(world, pack, "approve-legal", "tess").status_code == 200
    assert status_of(world, pack) == "expert_review"


def test_sending_it_back_clears_the_approvals_and_needs_a_reason(world):
    pack = to_review(world)
    step(world, pack, "approve-legal", "tess")
    assert step(world, pack, "reject", "iyer").status_code == 422           # no reason
    r = step(world, pack, "reject", "iyer", note="Retention period is wrong")
    back = json.loads(r.content)["pack"]
    assert back["status"] == "draft" and back["approvals"] == {}
    assert back["note"] == "Retention period is wrong"


def test_changing_a_pack_after_a_rejection_means_a_fresh_set_of_approvals(world):
    pack = to_review(world)
    step(world, pack, "approve-legal", "tess")
    step(world, pack, "reject", "tess", note="Fix the emergency number")
    step(world, pack, "edit", manifest=full(days=14))
    step(world, pack, "validate")
    step(world, pack, "submit")
    assert step(world, pack, "approve-clinical", "iyer").status_code == 200
    assert status_of(world, pack) == "expert_review"                      # legal approval is gone


# ------------------------------------------------------------------ after signing
def signed(world, **kw):
    from tests.test_readiness import approve_purposes
    approve_purposes(world)
    pack = to_review(world, **kw)
    step(world, pack, "approve-legal", "tess")
    step(world, pack, "approve-clinical", "iyer")
    assert status_of(world, pack) == "signed"
    return pack


def test_either_kind_of_reviewer_can_suspend_but_it_needs_a_reason(world):
    pack = signed(world)
    assert step(world, pack, "suspend", "iyer").status_code == 422
    assert step(world, pack, "suspend", "iyer", note="Regulator query").status_code == 200
    assert step(world, pack, "suspend", "tess", note="Again").status_code == 200   # harmless
    assert status_of(world, pack) == "suspended"


def test_a_suspended_pack_comes_back_only_as_a_new_draft_revision(world):
    pack = signed(world)
    step(world, pack, "suspend", "tess", note="Evidence expired")
    assert step(world, pack, "approve-legal", "tess").status_code == 409     # not a way back
    r = step(world, pack, "revalidate")
    newer = json.loads(r.content)["pack"]
    assert newer["status"] == "draft" and newer["revision"] == 2 and newer["approvals"] == {}
    assert status_of(world, pack) == "retired"


def test_only_a_signed_or_suspended_pack_can_be_retired(world):
    pack = make(world)
    assert step(world, pack, "retire").status_code == 409
    done = signed(world, ref="gb-other")
    assert step(world, done, "retire").status_code == 200
    assert step(world, done, "retire").status_code == 200                    # harmless
    assert step(world, done, "suspend", "tess", note="Too late").status_code == 409


def test_a_signed_pack_past_its_expiry_is_shown_as_expired(world):
    pack = signed(world)
    with tenant_transaction(world.ctx):
        from modules.jurisdiction.models import CountryPack
        row = CountryPack.objects.get(public_id=pack["id"])
        row.manifest["validity"]["expires_on"] = "2020-01-01"
        row.save(update_fields=["manifest"])
    assert next(p for p in packs(world) if p["id"] == pack["id"])["expired"] is True


def test_there_is_no_way_to_make_a_pack_active(world):
    pack = signed(world)
    for name in ("activate", "stage", "go-live", "active"):
        assert step(world, pack, name).status_code == 404
    from modules.jurisdiction.models import PackStatus
    assert "active" not in PackStatus.values


# ------------------------------------------------------------------ the record
def test_every_step_is_audited(world):
    pack = signed(world)
    with tenant_transaction(world.ctx):
        found = list(AuditEvent.objects.filter(object_ref=pack["id"]).order_by("chain_seq"))
    assert [e.action for e in found] == [
        "jurisdiction.created", "jurisdiction.validated", "jurisdiction.submitted",
        "jurisdiction.approved_legal", "jurisdiction.approved_clinical", "jurisdiction.signed"]


# ------------------------------------------------------------------ AT-16: one signed revision
def test_two_revisions_of_one_pack_can_never_both_be_signed(world):
    """Even a second request that races past the application is refused by the database."""
    from django.db import IntegrityError, transaction

    from foundation.cell_context import tenant_transaction
    from modules.jurisdiction.models import CountryPack, PackStatus
    pack = signed(world)
    with tenant_transaction(world.ctx):
        first = CountryPack.objects.get(public_id=pack["id"])
        rival = CountryPack(pack_ref=first.pack_ref, country=first.country, service=first.service,
                            revision=first.revision + 1, manifest=first.manifest,
                            author_ref=first.author_ref, content_hash="0" * 64,
                            status=PackStatus.SIGNED, cell_id=first.cell_id,
                            tenant_id=first.tenant_id)
        with pytest.raises(IntegrityError), transaction.atomic():
            rival.save()


# ---------------------------------------------------------- AT-14: a preflight changes nothing
def test_a_preflight_shows_what_signing_would_enable_and_changes_nothing(world):
    from foundation.cell_context import tenant_transaction
    from modules.evidence.models import AuditEvent
    from modules.jurisdiction.models import CountryPack, PackApproval
    pack = make(world)

    def state():
        with tenant_transaction(world.ctx):
            rows = list(CountryPack.objects.order_by("created_at").values(
                "public_id", "status", "entity_version", "updated_at"))
            changes = AuditEvent.objects.filter(action__startswith="jurisdiction.").count()
            return rows, PackApproval.objects.count(), changes      # the read itself is logged

    before = state()
    r = call(world, "GET", f"platform/packs/{pack['id']}/preflight")
    assert r.status_code == 200, r.content
    got = json.loads(r.content)["preflight"]
    assert got["changes_nothing"] is True and got["status"] == "draft"
    assert set(got["would_enable"]) == {n for n, v in pack["manifest"]["capabilities"].items() if v}
    assert got["newly_enabled"] == got["would_enable"] and got["already_enabled"] == []
    assert state() == before                                           # not one row changed
    assert call(world, "GET", "platform/packs/no-such-pack/preflight").status_code == 404


# ---------------------------------------------------------- AT-14 (DEV-658): a real rehearsal
def test_the_preflight_rehearses_the_activation_and_undoes_it(world):
    """The pack is really activated inside a savepoint, the market read back as customers would
    see it, and everything rolled back: before and after are shown, and the pack is unchanged."""
    from tests.test_clinician import Practice
    from tests.test_emergency_number import set_country

    customer = Practice()
    set_country(world, customer, "GB")
    manifest = full()
    manifest["settings"]["min_group"] = 25
    pack = to_review(world, manifest=manifest)
    r = call(world, "GET", f"platform/packs/{pack['id']}/preflight")
    assert r.status_code == 200, r.content
    got = json.loads(r.content)["preflight"]["rehearsal"]
    assert got["before"]["capabilities"] == [] and got["before"]["emergency_number"] is None
    assert got["after"]["capabilities"] == ["booking", "provider_directory"]
    assert got["after"]["emergency_number"] == "112" and got["after"]["min_group"] == 25
    assert got["after"]["data_request_days"] == 30
    assert set(got["changed"]) >= {"capabilities", "emergency_number", "min_group"}
    assert got["customers"] == 1 and got["rolled_back"] is True
    assert status_of(world, pack) == "expert_review"             # still waiting for sign-off
    with tenant_transaction(world.ctx):
        assert not AuditEvent.objects.filter(action__startswith="jurisdiction.signed").exists()


# ---------------------------------------------------------- AT-11 (DEV-659): schema versions
@pytest.mark.parametrize("version", [2, 0, "1", 1.5, True, None])
def test_a_manifest_for_a_schema_version_we_do_not_support_is_refused(version):
    from foundation.errors import ZoikoError

    manifest = full()
    manifest["schema_version"] = version
    with pytest.raises(ZoikoError) as refused:
        normalize(manifest)
    assert list(refused.value.fields) == ["schema_version"]


def test_version_one_stated_or_not_is_the_same_pack():    # signed packs keep their fingerprint
    stated = {**full(), "schema_version": 1}
    assert normalize(stated) == normalize(full())


# ---------------------------------------------- GHE-06 AT-26: an older, broader pack never widens
def gb_capabilities(world):
    from modules.jurisdiction.services import enabled_capabilities
    with tenant_transaction(world.ctx):
        return enabled_capabilities("GB")


def test_an_older_broader_pack_never_widens_what_the_newest_allows(world):
    signed(world, ref="gb-old")
    assert gb_capabilities(world) == {"provider_directory", "booking"}
    newer = signed(world, ref="gb-new", manifest=full(
        capabilities={"provider_directory": True, "booking": False}))
    assert gb_capabilities(world) == {"provider_directory"}
    step(world, newer, "suspend", "tess", note="Regulator query")
    assert gb_capabilities(world) == set()                   # the old one does not stand in
def test_a_pack_cannot_switch_on_what_has_no_stated_purpose(world):
    """GHE-08 AT01 (DEV-612): an unknown intended purpose blocks enabling; a withdrawn one
    takes the capability off again."""
    from modules.jurisdiction.api import enabled_capabilities
    from modules.safety.models import IntendedPurpose

    def statements(name, status):
        with tenant_transaction(world.ctx):
            IntendedPurpose.objects.filter(capability=name).update(status=status)

    def on():
        with tenant_transaction(world.ctx):
            return sorted(enabled_capabilities("GB"))

    statements("booking", "draft")                      # nobody has approved what it is for
    pack = to_review(world)
    assert pack["no_purpose"] == ["booking"]
    for name, who in (("approve-legal", "tess"), ("approve-clinical", "iyer")):
        r = step(world, pack, name, who)
        assert r.status_code == 422 and "purpose.booking" in r.content.decode(), r.content
    assert on() == []

    statements("booking", "approved")
    assert step(world, pack, "approve-legal", "tess").status_code == 200
    assert step(world, pack, "approve-clinical", "iyer").status_code == 200
    assert on() == ["booking", "provider_directory"]

    statements("booking", "retired")
    assert on() == ["provider_directory"]
    assert packs(world)[0]["no_purpose"] == ["booking"]
