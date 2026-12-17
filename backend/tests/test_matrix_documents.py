"""The requirements matrix the release gate reads (the seed files) and the trace documents people
read say the same thing about every requirement."""
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SEEDS = ROOT / "backend/modules/traceability/seed"
DOCUMENTS = {"ghe04": "PACKS", "ghe06": "IDENTITY", "ghe08": "SAFETY", "ghe12": "WORKFLOW",
             "ghe13": "API", "ghe16": "COMMS", "ghe18": "OPERATIONS"}
WORDS = {"Met": "met", "Partly": "partly", "Not built": "not_built"}


def _rows(seed: str) -> list[dict]:
    data = json.loads((SEEDS / f"{seed}.json").read_text(encoding="utf-8"))
    return data if isinstance(data, list) else next(v for v in data.values() if isinstance(v, list))


def _stated(document: str) -> dict[str, str]:
    out = {}
    for line in (ROOT / f"docs/{document}-TRACE.md").read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.split("|")]
        status = next((WORDS[c] for c in cells if c in WORDS), None)
        if status and len(cells) > 3:
            out[cells[1]] = status
    return out


@pytest.mark.parametrize("seed, document", DOCUMENTS.items())
def test_the_seed_and_the_document_agree(seed, document):
    stated, rows = _stated(document), _rows(seed)
    differ = {r["req_id"]: (r["status"], stated.get(r["req_id"])) for r in rows
              if stated.get(r["req_id"]) != r["status"]}
    assert differ == {}, "(seed, document)"


@pytest.mark.parametrize("seed, document", DOCUMENTS.items())
def test_the_documents_totals_are_the_counts(seed, document):
    text = (ROOT / f"docs/{document}-TRACE.md").read_text(encoding="utf-8")
    said = re.search(r"Totals: (\d+) met, (\d+) partly, (\d+) not built \(of (\d+)\)", text)
    if said is None:
        pytest.skip("this document states no totals")
    states = [r["status"] for r in _rows(seed)]
    assert [int(n) for n in said.groups()] == [
        states.count("met"), states.count("partly"), states.count("not_built"), len(states)]
