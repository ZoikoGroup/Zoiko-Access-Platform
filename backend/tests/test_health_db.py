from unittest import mock

import pytest

from foundation import aws, crypto


@pytest.mark.django_db
def test_readyz_is_ready_when_the_database_answers(client):
    response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_readyz_reports_unavailable_and_leaks_nothing_when_the_database_is_down(client):
    with mock.patch("foundation.health.connection") as fake:
        fake.cursor.side_effect = Exception("could not connect: host=db password=hunter2")
        response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
    assert b"hunter2" not in response.content


@pytest.mark.django_db
def test_readyz_reports_unavailable_when_kms_key_is_unavailable_and_recovers(
    client, settings, monkeypatch
):
    real = b"r" * 32
    token = crypto._tenant_key(real, "t-1")
    assert len(token) == 32
    sealed = None

    monkeypatch.setattr(aws, "kms_decrypt", lambda blob: real)
    crypto._unwrapped.clear()
    settings.FIELD_KEY_SOURCE = "aws_kms"
    settings.FIELD_KEYS = "kms1:d3JhcHBlZC1ibG9i"
    settings.FIELD_KEY_ID = "kms1"
    try:
        sealed = crypto.encrypt("Asha Rao", tenant_id="t-1", context="person:p1:legal_name")
        # Simulate fresh startup where KMS is temporarily unavailable: cell degraded, no bypass.
        crypto._unwrapped.clear()
        monkeypatch.setattr(
            aws,
            "kms_decrypt",
            mock.Mock(side_effect=aws.AwsError("kms key arn:aws:kms:secret-detail failed")),
        )
        degraded = client.get("/readyz")
        assert degraded.status_code == 503
        assert degraded.json() == {"status": "unavailable"}
        assert b"secret-detail" not in degraded.content
        with pytest.raises(crypto.CryptoError):
            crypto.decrypt(sealed, tenant_id="t-1", context="person:p1:legal_name")

        # Once KMS responds again, readiness recovers and decryption succeeds.
        monkeypatch.setattr(aws, "kms_decrypt", lambda blob: real)
        recovered = client.get("/readyz")
        assert recovered.status_code == 200
        assert recovered.json() == {"status": "ready"}
        assert (
            crypto.decrypt(sealed, tenant_id="t-1", context="person:p1:legal_name") == "Asha Rao"
        )
    finally:
        crypto._unwrapped.clear()


@pytest.mark.django_db
@pytest.mark.parametrize("bad_keys,bad_id", [("", "t1"), ("bad", "t1"), (None, "missing")])
def test_readyz_reports_unavailable_when_field_keys_are_misconfigured(
    client, settings, bad_keys, bad_id
):
    if bad_keys is not None:
        settings.FIELD_KEYS = bad_keys
    settings.FIELD_KEY_ID = bad_id
    response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}
