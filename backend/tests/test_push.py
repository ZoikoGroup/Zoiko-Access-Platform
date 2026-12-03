"""Push notifications on a patient's own devices (A11): standard Web Push, with the fixed "update"
wording only, encrypted for the device (RFC 8291) and signed with Zoiko's key (RFC 8292)."""
import json
import struct

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from foundation import push
from foundation.cell_context import tenant_transaction
from foundation.models import MailState, QueuedPush
from foundation.timeutil import utc_now
from modules.comms import api as comms
from modules.comms.models import PushSubscription
from modules.trust import api as trust
from tests.test_clinician import Practice
from tests.test_email_notices import confirmed_booking

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("rls_probe")]

# A made-up VAPID key for the tests (raw P-256 private value, base64url).
_SERVER = ec.generate_private_key(ec.SECP256R1())
VAPID = push.b64u(_SERVER.private_numbers().private_value.to_bytes(32, "big"))


@pytest.fixture(autouse=True)
def dev_login(settings):
    settings.DEBUG = True
    settings.DEV_AUTH_STUB = True
    settings.PATIENT_APP_URL = "http://patient.test"
    settings.PUSH_PROVIDER = "console"
    settings.VAPID_PRIVATE_KEY = VAPID
    settings.VAPID_SUBJECT = "mailto:push@example.org"
    comms.register_subscribers()


@pytest.fixture
def p():
    return Practice()


class Device:
    """A browser: its own key pair and auth secret, as PushManager.subscribe() makes them."""

    def __init__(self, endpoint="https://fcm.googleapis.com/fcm/send/device-1"):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.auth = b"0123456789abcdef"
        self.endpoint = endpoint

    @property
    def raw(self) -> bytes:
        return self.key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)

    def subscription(self):
        return {"endpoint": self.endpoint,
                "keys": {"p256dh": push.b64u(self.raw), "auth": push.b64u(self.auth)}}

    def read(self, body: bytes) -> dict:
        """Decrypt as a browser does (RFC 8291 / RFC 8188, one record)."""
        salt, rs, idlen = body[:16], *struct.unpack("!IB", body[16:21])
        server_raw = body[21:21 + idlen]
        sealed = body[21 + idlen:]
        assert rs == 4096
        server = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), server_raw)
        shared = self.key.exchange(ec.ECDH(), server)
        ikm = HKDF(hashes.SHA256(), 32, salt=self.auth,
                   info=b"WebPush: info\x00" + self.raw + server_raw).derive(shared)
        cek = HKDF(hashes.SHA256(), 16, salt=salt,
                   info=b"Content-Encoding: aes128gcm\x00").derive(ikm)
        nonce = HKDF(hashes.SHA256(), 12, salt=salt,
                     info=b"Content-Encoding: nonce\x00").derive(ikm)
        plain = AESGCM(cek).decrypt(nonce, sealed, None)
        assert plain.endswith(b"\x02")
        return json.loads(plain[:-1])


def turn_on(p, device, subject="pat", label="Chrome on Android"):
    return p.post("my/push", {"subscription": device.subscription(), "label": label},
                  subject=subject)


# ------------------------------------------------------------------ the standards
def test_a_message_is_readable_only_by_the_device_it_was_made_for():
    device, other = Device(), Device()
    sealed = push.encrypt_for(push.Target(**{
        "endpoint": device.endpoint, "p256dh": device.subscription()["keys"]["p256dh"],
        "auth": push.b64u(device.auth)}), b'{"title": "t", "body": "b"}')
    assert device.read(sealed) == {"title": "t", "body": "b"}
    with pytest.raises(Exception):  # noqa: B017 - any failure: the other device cannot read it
        other.read(sealed)


def test_each_request_is_signed_with_zoikos_key_for_that_push_service_only():
    header = push.vapid_header("https://fcm.googleapis.com/fcm/send/x", now=1_000_000)
    token, key = header.removeprefix("vapid t=").split(", k=")
    head, claims, sig = token.split(".")
    assert json.loads(push.unb64u(head)) == {"typ": "JWT", "alg": "ES256"}
    body = json.loads(push.unb64u(claims))
    assert body == {"aud": "https://fcm.googleapis.com", "exp": 1_000_000 + 12 * 3600,
                    "sub": "mailto:push@example.org"}
    raw = push.unb64u(sig)
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), push.unb64u(key))
    signature = encode_dss_signature(int.from_bytes(raw[:32], "big"),
                                     int.from_bytes(raw[32:], "big"))
    public.verify(signature, f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))
    assert key == push.public_key()


def test_without_a_provider_or_a_key_push_is_not_offered(settings, p):
    settings.PUSH_PROVIDER = ""
    assert p.get("my/push", subject="pat").json()["available"] is False
    assert turn_on(p, Device()).status_code == 503
    settings.PUSH_PROVIDER, settings.VAPID_PRIVATE_KEY = "webpush", ""
    assert push.public_key() == "" and push.available() is False


# ------------------------------------------------------------------ turning it on and off
def test_a_patient_turns_push_on_for_a_device_and_off_again(p):
    got = p.get("my/push", subject="pat").json()
    assert got["available"] is True and got["public_key"] == push.public_key()
    assert not got["devices"]
    device = Device()
    on = turn_on(p, device).json()
    (shown,) = on["devices"]
    assert shown["label"] == "Chrome on Android"
    assert turn_on(p, device).json()["devices"] == on["devices"]           # same device: one row
    with tenant_transaction(p.clinic.ctx):
        row = PushSubscription.objects.get()
        assert device.endpoint not in row.target_enc and device.endpoint not in row.endpoint_digest
    off = p.post("my/push", {"off": shown["id"]}, subject="pat").json()
    assert off["devices"] == []
    with tenant_transaction(p.clinic.ctx):
        row = PushSubscription.objects.get()
        assert row.end_reason == "turned_off" and row.target_enc == ""


@pytest.mark.parametrize("endpoint", [
    "http://fcm.googleapis.com/fcm/send/x",                 # not https
    "https://internal.zoiko.local/steal",                  # not a push service
    "https://fcm.googleapis.com:8443/fcm/send/x",          # a port
    "https://evil.example/web.push.apple.com",
])
def test_only_real_push_services_are_accepted(p, endpoint):
    assert turn_on(p, Device(endpoint)).status_code == 422


def test_keys_that_do_not_work_are_refused(p):
    bad = Device().subscription()
    bad["keys"]["p256dh"] = push.b64u(b"\x04" + b"\x01" * 64)                 # not on the curve
    assert p.post("my/push", {"subscription": bad}, subject="pat").status_code == 422


# ------------------------------------------------------------------ doctors and staff
def test_a_doctor_turns_push_on_for_their_own_device(p):
    assert turn_on(p, Device(), subject="doc").status_code == 200
    assert len(p.get("my/push", subject="doc").json()["devices"]) == 1
    assert p.get("my/push", subject="pat").json()["devices"] == []        # each login its own


def test_a_critical_result_pushes_the_ordering_doctor_with_the_urgent_wording(p):
    from foundation.texts import TEMPLATES

    turn_on(p, Device(), subject="doc")
    with tenant_transaction(p.clinic.ctx):
        comms.alert_critical_result(p.doc)
    (row,) = QueuedPush.objects.filter(kind="critical_result")
    assert row.body == TEMPLATES["urgent"][0] and row.urgency == "high"   # never what or whom


def test_a_push_alone_never_counts_as_reaching_the_doctor(p):
    from modules.comms.models import UrgentFailure

    turn_on(p, Device(), subject="doc")
    with tenant_transaction(p.clinic.ctx):
        assert comms.alert_critical_result(p.doc, request_ref="REQ0001") == 0
        assert UrgentFailure.objects.filter(orderer_ref=p.doc).count() == 1   # staff still told
    assert QueuedPush.objects.filter(kind="critical_result").count() == 1


def test_staff_and_doctors_can_turn_on_their_own_devices(p):
    for who in ("ops", "doc"):
        assert p.get("my/push", subject=who).status_code == 200
        on = turn_on(p, Device(f"https://fcm.googleapis.com/fcm/send/{who}"), subject=who)
        assert on.status_code == 200 and len(on.json()["devices"]) == 1


def test_a_payer_or_another_kind_of_login_cannot_use_the_switch(p):
    p.login("payer", trust.ActorType.PAYER_USER, "R07")
    assert p.get("my/push", subject="payer").status_code == 403


# ------------------------------------------------------------------ what is sent
def test_a_change_to_the_patients_care_queues_one_push_with_no_care_details(p):
    turn_on(p, Device())
    confirmed_booking(p)
    (row,) = QueuedPush.objects.all()
    assert row.title == "Zoiko Access"
    assert row.body == "There is an update for you on Zoiko Access. Sign in to see it."
    for secret in ("Cardiology", "North", "doc", "2027", "09:00", p.person):
        assert secret not in row.body


def test_the_worker_sends_it_readably_to_the_device_then_wipes_it(p):
    device = Device()
    turn_on(p, device)
    confirmed_booking(p)
    seen = []
    assert push.send_due_pushes(send=lambda t, body, urgency: seen.append((t, body, urgency))) == 1
    ((target, body, urgency),) = seen
    assert target.endpoint == device.endpoint and urgency == "normal"
    assert device.read(body)["body"].startswith("There is an update for you")
    row = QueuedPush.objects.get()
    assert row.state == MailState.SENT and row.target_enc == "" and row.body == ""


def test_a_device_the_push_service_says_is_gone_is_ended(p):
    turn_on(p, Device())
    confirmed_booking(p)

    def gone(*_):
        raise push.Gone("410")

    push.send_due_pushes(send=gone)
    assert QueuedPush.objects.get().state == MailState.FAILED
    assert comms.push.end_gone_subscriptions() == 1
    with tenant_transaction(p.clinic.ctx):
        assert PushSubscription.objects.get().end_reason == "gone"
    assert comms.push.end_gone_subscriptions() == 0


def test_a_failed_send_is_tried_again_later(p):
    turn_on(p, Device())
    confirmed_booking(p)

    def down(*_):
        raise push.PushError("status 503")

    push.send_due_pushes(send=down)
    row = QueuedPush.objects.get()
    assert row.state == MailState.QUEUED and row.attempts == 1 and row.target_enc


def test_nothing_is_queued_when_push_is_off_or_the_patient_has_no_device(settings, p):
    confirmed_booking(p)
    assert not QueuedPush.objects.exists()
    turn_on(p, Device())
    settings.PUSH_PROVIDER = ""
    confirmed_booking(p)
    assert not QueuedPush.objects.exists()


@pytest.mark.parametrize("template", ["code", "not-a-template"])
def test_a_push_carries_no_value_and_only_known_wording(template):
    from django.db import transaction

    from foundation.errors import ZoikoError

    with transaction.atomic(), pytest.raises(ZoikoError):
        push.queue_push(kind="x", subscription_ref="r", target=push.Target("e", "p", "a"),
                        template=template)


# ---------------------------------------------------------------- urgent pushes: doctors, staff
def critical_for(p, actor):
    with tenant_transaction(p.clinic.ctx):
        return comms.alert_critical_result(actor, "req-1")


def test_a_critical_result_pushes_the_doctor_with_the_urgent_line_and_nothing_else(p):
    device = Device()
    assert turn_on(p, device, subject="doc").status_code == 200
    critical_for(p, p.doc)
    (row,) = QueuedPush.objects.all()
    assert row.kind == "critical_result" and row.urgency == "high"
    assert row.body == "A result needs your attention on Zoiko Access. Please sign in now."
    for secret in ("req-1", p.person, "critical", "haemoglobin"):
        assert secret not in row.body
    seen = []
    assert push.send_due_pushes(send=lambda t, body, urgency: seen.append((t, body, urgency))) == 1
    ((target, body, urgency),) = seen
    assert target.endpoint == device.endpoint and urgency == "high"
    assert device.read(body)["body"].startswith("A result needs your attention")


def test_a_doctor_with_no_device_gets_no_push(p):
    critical_for(p, p.doc)
    assert QueuedPush.objects.count() == 0


def test_a_push_never_counts_as_having_reached_the_doctor(p):
    turn_on(p, Device(), subject="doc")
    critical_for(p, p.doc)                       # no confirmed email, no proved number
    assert QueuedPush.objects.count() == 1
    with tenant_transaction(p.clinic.ctx):
        assert len(comms.open_urgent_failures()) == 1      # staff are still told to ring them


def test_the_daily_reminder_for_an_administrator_goes_once_a_day_per_device(p):
    boss = p.login("boss", trust.ActorType.FACILITY_USER, "R13")
    turn_on(p, Device(), subject="boss")
    today = utc_now().date()          # the day the push is really queued, whenever the test runs

    def remind(day):
        with tenant_transaction(p.clinic.ctx):
            return comms.push.push_to_login(
                boss, kind="hold_escalation", template="urgent_staff",
                urgency="high", once_on=day)

    assert remind(today) == 1 and remind(today) == 0
    assert QueuedPush.objects.filter(kind="hold_escalation").count() == 1
    row = QueuedPush.objects.get(kind="hold_escalation")
    assert row.body == "Something at your clinic needs a decision on Zoiko Access. Please sign in."
