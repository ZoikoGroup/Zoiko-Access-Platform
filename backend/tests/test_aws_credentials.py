"""Where AWS credentials come from (DEV-411): fixed keys in the environment, or, on AWS ECS, the
task's own role through the container credentials endpoint, cached until shortly before expiry."""
import datetime as dt
import io
import json

import pytest

from foundation import aws

NOW = dt.datetime(2026, 12, 1, 12, 0, tzinfo=dt.timezone.utc)


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
                 "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(aws, "_cached", None)


def endpoint(monkeypatch, expires="2026-12-01T18:00:00Z", fail=False):
    asked: list[str] = []

    def fake(url, timeout):
        asked.append(url)
        if fail:
            raise OSError("down")
        return io.BytesIO(json.dumps({"AccessKeyId": "ASIATASK", "SecretAccessKey": "secret",
                                      "Token": "tok", "Expiration": expires}).encode())

    monkeypatch.setattr(aws.urllib.request, "urlopen", fake)
    return asked


def test_fixed_keys_in_the_environment_come_first(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIAFIXED")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "s")
    monkeypatch.setenv("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "/v2/credentials/x")
    asked = endpoint(monkeypatch)
    assert aws.credentials(NOW).access_key == "AKIAFIXED" and asked == []


def test_the_task_role_is_used_on_ecs_and_cached_until_near_expiry(monkeypatch):
    monkeypatch.setenv("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "/v2/credentials/abc")
    asked = endpoint(monkeypatch)
    got = aws.credentials(NOW)
    assert (got.access_key, got.token) == ("ASIATASK", "tok")
    assert asked == ["http://169.254.170.2/v2/credentials/abc"]
    aws.credentials(NOW + dt.timedelta(hours=5))                 # still fresh: no second call
    assert len(asked) == 1
    aws.credentials(NOW + dt.timedelta(hours=5, minutes=56))     # within 5 minutes of expiry
    assert len(asked) == 2


def test_no_credentials_or_a_failing_endpoint_is_an_aws_error(monkeypatch):
    with pytest.raises(aws.AwsError):
        aws.credentials(NOW)
    monkeypatch.setenv("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "/v2/credentials/abc")
    endpoint(monkeypatch, fail=True)
    with pytest.raises(aws.AwsError):
        aws.credentials(NOW)
    monkeypatch.setenv("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "//evil.example/x")
    with pytest.raises(aws.AwsError):
        aws.credentials(NOW)
