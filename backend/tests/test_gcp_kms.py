"""Google Cloud KMS holds the master key (DEV-894): the field keys are stored wrapped, unwrapped by
Cloud KMS as the Cloud Run service's own identity, kept in memory only, and nothing about the key or
Google's answer ever reaches an error message."""

import base64
import email.message
import io
import json
import urllib.error
from types import SimpleNamespace

import pytest

from foundation import crypto, gcp
from foundation.release_check import release_problems

KEY = "projects/zoiko-prod-uk/locations/europe-west2/keyRings/zoiko/cryptoKeys/field-keys"
REAL = b"g" * 32


class FakeGoogle:
    """Answers the metadata server and Cloud KMS the way Google does, and remembers the calls."""

    def __init__(self, kms_status=200, plaintext=REAL, token_life=3600):
        self.calls = []
        self.kms_status, self.plaintext, self.token_life = kms_status, plaintext, token_life

    def __call__(self, request, timeout=None):
        self.calls.append(SimpleNamespace(
            url=request.full_url, headers=dict(request.header_items()), body=request.data))
        if request.full_url == gcp.METADATA_IDENTITY_URL:
            return io.BytesIO(json.dumps({"access_token": f"tok{len(self.calls)}",
                                          "expires_in": self.token_life}).encode())
        if self.kms_status != 200:
            raise urllib.error.HTTPError(request.full_url, self.kms_status,
                                         "projects/secret-detail refused",
                                         email.message.Message(), None)
        return io.BytesIO(json.dumps(
            {"plaintext": base64.b64encode(self.plaintext).decode()}).encode())


@pytest.fixture(autouse=True)
def fresh(settings, monkeypatch):
    monkeypatch.delenv("GCP_ACCESS_TOKEN", raising=False)
    settings.GCP_KMS_KEY = KEY
    gcp.forget_token()
    crypto._unwrapped.clear()
    yield
    gcp.forget_token()
    crypto._unwrapped.clear()


def use(monkeypatch, fake):
    monkeypatch.setattr(gcp.urllib.request, "urlopen", fake)
    return fake


def test_kms_is_asked_at_the_right_key_with_the_services_own_token(monkeypatch):
    google = use(monkeypatch, FakeGoogle())
    assert gcp.kms_decrypt("d3JhcHBlZA==") == REAL
    token_call, kms_call = google.calls
    assert token_call.url == gcp.METADATA_IDENTITY_URL
    assert token_call.headers["Metadata-flavor"] == "Google"
    assert kms_call.url == f"https://cloudkms.googleapis.com/v1/{KEY}:decrypt"
    assert kms_call.headers["Authorization"] == "Bearer tok1"
    assert json.loads(kms_call.body) == {"ciphertext": "d3JhcHBlZA=="}


def test_the_token_is_kept_until_shortly_before_it_ends(monkeypatch):
    google = use(monkeypatch, FakeGoogle(token_life=3600))
    assert gcp.access_token(now=1000.0) == "tok1"
    assert gcp.access_token(now=1000.0 + 3600 - 61) == "tok1"            # still kept
    assert gcp.access_token(now=1000.0 + 3600 - 59) == "tok2"            # refreshed early
    assert len(google.calls) == 2


def test_a_refused_token_is_forgotten_so_the_next_call_fetches_a_new_one(monkeypatch):
    use(monkeypatch, FakeGoogle(kms_status=401))
    with pytest.raises(gcp.GcpError):
        gcp.kms_decrypt("d3JhcHBlZA==")
    assert gcp._token["value"] == ""


@pytest.mark.parametrize("name", ["", "my-key", "projects/x/locations/l/keyRings/r",
                                  KEY + "/cryptoKeyVersions/1", KEY + "?alt=1"])
def test_a_missing_or_odd_key_name_is_refused_before_anything_is_sent(settings, monkeypatch, name):
    google = use(monkeypatch, FakeGoogle())
    settings.GCP_KMS_KEY = name
    with pytest.raises(gcp.GcpError) as caught:
        gcp.kms_decrypt("d3JhcHBlZA==")
    assert google.calls == []
    assert "ZOIKO_GCP_KMS_KEY" in str(caught.value) and (not name or name not in str(caught.value))


@pytest.mark.parametrize(("status", "said"), [(403, "kms answered 403"), (500, "kms answered 500")])
def test_a_failure_names_only_the_service_and_status(monkeypatch, status, said):
    use(monkeypatch, FakeGoogle(kms_status=status))
    with pytest.raises(gcp.GcpError) as caught:
        gcp.kms_decrypt("d3JhcHBlZA==")
    assert str(caught.value) == said
    assert "secret-detail" not in str(caught.value) and KEY not in str(caught.value)


def test_field_keys_wrapped_by_cloud_kms_encrypt_and_decrypt_and_are_unwrapped_once(settings,
                                                                                     monkeypatch):
    asked = []

    def kms_decrypt(blob):
        asked.append(blob)
        return REAL

    monkeypatch.setattr(gcp, "kms_decrypt", kms_decrypt)
    settings.FIELD_KEY_SOURCE = "gcp_kms"
    settings.FIELD_KEYS = "g1:d3JhcHBlZC1ibG9i"
    settings.FIELD_KEY_ID = "g1"
    sealed = crypto.encrypt("Asha Rao", tenant_id="t-1", context="person:p1:legal_name")
    assert crypto.decrypt(sealed, tenant_id="t-1", context="person:p1:legal_name") == "Asha Rao"
    assert crypto.known_key_ids() == frozenset({"g1"})
    assert asked == ["d3JhcHBlZC1ibG9i"]                     # asked once, then kept in memory


def test_when_cloud_kms_fails_nothing_is_readable_and_nothing_leaks(settings, monkeypatch):
    def broken(blob):
        raise gcp.GcpError("kms answered 403")

    monkeypatch.setattr(gcp, "kms_decrypt", broken)
    settings.FIELD_KEY_SOURCE = "gcp_kms"
    settings.FIELD_KEYS = "g1:d3JhcHBlZC1ibG9i"
    with pytest.raises(crypto.CryptoError) as caught:
        crypto.encrypt("hello", tenant_id="t-1", context="x")
    assert str(caught.value) == ""


def test_a_key_cloud_kms_gives_back_at_the_wrong_length_is_refused(settings, monkeypatch):
    monkeypatch.setattr(gcp, "kms_decrypt", lambda blob: b"short")
    settings.FIELD_KEY_SOURCE = "gcp_kms"
    settings.FIELD_KEYS = "g1:d3JhcHBlZC1ibG9i"
    with pytest.raises(crypto.CryptoError):
        crypto.encrypt("hello", tenant_id="t-1", context="x")


def _key_problems(settings):
    return [p for p in release_problems(settings) if "key service" in p or "Cloud KMS key" in p]


def test_the_release_check_accepts_cloud_kms_only_with_a_named_key(settings):
    settings.FIELD_KEY_SOURCE = "gcp_kms"
    assert _key_problems(settings) == []
    settings.GCP_KMS_KEY = ""
    assert _key_problems(settings) == [
        "the Google Cloud KMS key is not named (ZOIKO_GCP_KMS_KEY)"]
    settings.FIELD_KEY_SOURCE = "env"
    assert _key_problems(settings) == [
        "the field encryption keys are not held by the key service "
        "(ZOIKO_KEY_SOURCE must be gcp_kms or aws_kms)"]
