"""A patient's own sign-up, finished the only way it can be since GHE-06 AT-28 (DEV-669): ask for
an account, open the link emailed to the address, choose the password, sign in. For tests that
need a signed-in, self-registered patient."""
from __future__ import annotations

import json
import re
from typing import Any

from django.test import Client

from foundation.models import QueuedEmail


def _post(path: str, body: dict[str, str]) -> Any:
    return Client().post(f"/api/v1/{path}", json.dumps(body), content_type="application/json")


def finish_link(login: str) -> str:
    """The token of the newest finish-sign-up link sent to this address."""
    mail = QueuedEmail.objects.filter(kind="finish_signup", to_address=login.strip().lower()
                                      ).order_by("-created_at").first()
    assert mail is not None, f"no finish-sign-up email for {login}"
    found = re.search(r"token=(\S+)", mail.body)
    assert found is not None, mail.body
    return found.group(1)


def finish(login: str, password: str) -> Any:
    """Open the newest link sent to this address and choose the password."""
    return _post("auth/reset-password", {"token": finish_link(login), "password": password})


def signed_up(organization: str, login: str, password: str) -> Any:
    """Sign up, finish from the email, sign in. Returns the sign-in answer (its "token")."""
    asked = _post("auth/register", {"organization": organization, "login": login})
    assert asked.status_code == 201, asked.content
    done = finish(login, password)
    assert done.status_code == 200, done.content
    signed = _post("auth/login", {"organization": organization, "login": login,
                                  "password": password})
    assert signed.status_code == 200, signed.content
    return signed
