"""The pre-commit hook installer adds and removes only its own hook (DEV-789)."""
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "install_hooks.py"

pytestmark = pytest.mark.skipif(
    not SCRIPT.exists(), reason="the scripts folder is not visible here")


def load(root):
    spec = importlib.util.spec_from_file_location("install_hooks", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.__dict__["ROOT"] = root
    return module


def run(module, monkeypatch, *args):
    monkeypatch.setattr("sys.argv", ["install_hooks.py", *args])
    return module.main()


def test_install_then_remove(tmp_path, monkeypatch):
    (tmp_path / ".git" / "hooks").mkdir(parents=True)
    hook = tmp_path / ".git" / "hooks" / "pre-commit"
    module = load(tmp_path)
    assert run(module, monkeypatch) == 0 and "check_secrets.py --staged" in hook.read_text()
    assert run(module, monkeypatch) == 0                          # again: just rewrites ours
    assert run(module, monkeypatch, "--remove") == 0 and not hook.exists()


def test_a_hook_that_is_not_ours_is_never_touched(tmp_path, monkeypatch):
    (tmp_path / ".git" / "hooks").mkdir(parents=True)
    hook = tmp_path / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
    module = load(tmp_path)
    assert run(module, monkeypatch) == 1 and run(module, monkeypatch, "--remove") == 0
    assert hook.read_text() == "#!/bin/sh\necho mine\n"


def test_outside_a_checkout_it_says_so(tmp_path, monkeypatch):
    assert run(load(tmp_path), monkeypatch) == 1
