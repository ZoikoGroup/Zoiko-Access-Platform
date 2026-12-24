"""HL7 v2 lab results (ORU^R01) turned into the FHIR Bundle the intake already takes (DEV-340).

Many lab systems still send HL7 v2. Rather than a second path with its own rules, a message is
translated into exactly the FHIR shape we accept (a DiagnosticReport and its Observations,
DEV-330), and then goes through the same checks: UK Core, approved code mappings, matching the
order, and held for a person when anything is wrong. Nothing about the patient is taken INTO the
report: names and numbers in the PID segment are ignored, and the report is about a per-order
pseudonym, as every FHIR message is. The one exception (DEV-583): the date of birth (PID-7) is read
to compare it with the one the patient agreed to share for this order, so a message for the wrong
patient is held; it is never filed or repeated. The original text is what gets stored if held.

Read: MSH (separators, message type), ORC/OBR (OBR-2 or ORC-2 placer order number = our request
id; OBR-4 what was tested; OBR-25 result status), OBX (OBX-2 value type NM or ST, OBX-3 the test,
OBX-5 value, OBX-6 unit, OBX-7 range "low-high", "<high" or ">low", OBX-8 flag, OBX-11 status),
NTE (the comment after OBR becomes the report's conclusion).
"""

from __future__ import annotations

import datetime as dt
import re
from typing import Any

from foundation import fhir

CODE_SYSTEMS = {
    "SCT": fhir.SNOMED, "SNM": fhir.SNOMED, "SNOMEDCT": fhir.SNOMED,
    "LN": "http://loinc.org", "LNC": "http://loinc.org",
}
# HL7 table 0078 abnormal flags -> the FHIR interpretation codes the intake reads.
FLAGS = {"N": "N", "A": "A", "H": "H", "L": "L", "HH": "HH", "LL": "LL", "AA": "AA",
         ">": "HH", "<": "LL"}
# OBR-25 / OBX-11 result status -> the FHIR status.
STATUS = {"F": "final", "C": "corrected", "A": "amended", "P": "preliminary", "X": "cancelled",
          "W": "entered-in-error", "R": "preliminary", "I": "registered"}
# HL7 table 0074 sections that are imaging (radiology, CT, MRI, ultrasound, nuclear medicine...).
IMAGING_SECTIONS = {"RAD", "RX", "CT", "CUS", "NMR", "NMS", "RUS", "VUS", "OUS", "XRC", "MR",
                    "US", "NM", "MG"}
_RANGE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*-\s*(-?\d+(?:\.\d+)?)\s*$")
_BOUND = re.compile(r"^([<>])\s*(-?\d+(?:\.\d+)?)$")                 # "<5", "> 2" (DEV-868)
_ID = re.compile(r"[^A-Za-z0-9\-.]")


def _status(value: str, where: str) -> str:
    """The FHIR status for an OBR-25 / OBX-11 code. A missing or unknown code is REFUSED, so the
    message is held for a person (DEV-369): guessing "final" could show a preliminary or
    unrecognised result to a doctor as finished (GHE-22 AT-015)."""
    found = STATUS.get(value.strip().upper())
    if found is None:
        raise Hl7Error(f"missing or unknown result status in {where}")
    return found


class Hl7Error(ValueError):
    """The text is not an ORU^R01 message this intake can read."""


def _unescape(text: str, enc: str) -> str:
    if len(enc) < 3:
        return text
    comp, rep, esc = enc[0], enc[1], enc[2]
    sub = enc[3] if len(enc) > 3 else "&"
    for code, char in (("F", "|"), ("S", comp), ("R", rep), ("T", sub), ("E", esc)):
        text = text.replace(f"{esc}{code}{esc}", char)
    return text


def parse(text: str) -> list[list[str]]:
    """The segments as lists of fields (field 0 is the segment name). MSH is shifted so MSH-1 is
    the field separator, as HL7 numbers it."""
    if not isinstance(text, str) or not text.startswith("MSH") or len(text) < 8:
        raise Hl7Error("not an HL7 v2 message")
    sep = text[3]
    segments = [s for s in re.split(r"\r\n|\r|\n", text) if s.strip()]
    out = []
    for s in segments:
        fields = s.split(sep)
        if fields[0] == "MSH":
            fields = ["MSH", sep, *fields[1:]]
        out.append(fields)
    return out


def _field(seg: list[str], n: int) -> str:
    return seg[n] if len(seg) > n else ""


def birth_date(text: str) -> str:
    """The date of birth (PID-7) of the patient the first result is for, as YYYY-MM-DD, or "" when
    the message gives no whole, real date: nothing to compare. Only ever used to compare."""
    try:
        segments = parse(text)
    except Hl7Error:
        return ""
    found = ""
    for segment in segments:
        if segment[0] == "OBR":
            break
        if segment[0] == "PID":              # the patient segment nearest before the result
            found = _field(segment, 7).strip()
    digits = found[:8]
    if len(digits) != 8 or not digits.isdigit():
        return ""
    try:
        return dt.date(int(digits[:4]), int(digits[4:6]), int(digits[6:])).isoformat()
    except ValueError:
        return ""


def patient_id_authorities(text: str) -> set[str]:
    """Who issued the patient numbers in PID-3 (the assigning authority of each), lower case. Only
    used to compare with the authority agreed for the connection (GHE-06 AT-11): the numbers
    themselves are never read out."""
    try:
        segments = parse(text)
    except Hl7Error:
        return set()
    enc = _field(segments[0], 2) or "^~\\&"
    part, repeat, sub = enc[0], enc[1:2] or "~", enc[3:4] or "&"
    found = ""
    for segment in segments:
        if segment[0] == "OBR":
            break
        if segment[0] == "PID":
            found = _field(segment, 3)
    names: set[str] = set()
    for number in found.split(repeat):
        pieces = number.split(part)
        if len(pieces) > 3:
            names.update(p.strip().lower() for p in pieces[3].split(sub)[:2] if p.strip())
    return names


def _concept(raw: str, enc: str) -> dict[str, Any] | None:
    """CE/CWE "code^text^system" -> a FHIR CodeableConcept, or None when there is no code."""
    parts = [_unescape(p, enc) for p in raw.split(enc[0])] if raw else []
    code = parts[0].strip() if parts else ""
    if not code:
        return None
    name = parts[1].strip() if len(parts) > 1 else ""
    system_id = parts[2].strip().upper() if len(parts) > 2 else ""
    system = CODE_SYSTEMS.get(system_id) or f"urn:hl7v2:local:{system_id or 'none'}"
    concept: dict[str, Any] = {"coding": [{"system": system, "code": code}]}
    if name:
        concept["text"] = name[:200]
    return concept


def _number(text: str) -> float | int | None:
    try:
        value = float(text)
    except ValueError:
        return None
    return int(value) if value.is_integer() and "." not in text else value


def to_fhir(text: str) -> dict[str, Any]:
    """An ORU^R01 message as the FHIR Bundle the intake takes. Raises Hl7Error when it cannot be
    read; anything it can read but the rules refuse is left to the same checks as FHIR."""
    segs = parse(text)
    msh = segs[0]
    enc = _field(msh, 2) or "^~\\&"
    message_type = _field(msh, 9).split(enc[0])
    if message_type[:2] != ["ORU", "R01"]:
        raise Hl7Error("only ORU^R01 lab results are taken")
    obr = next((s for s in segs if s[0] == "OBR"), None)
    orc = next((s for s in segs if s[0] == "ORC"), None)
    if obr is None:
        raise Hl7Error("no OBR segment")
    placer = (_field(obr, 2) or (_field(orc, 2) if orc else "")).split(enc[0])[0].strip()
    if not placer:
        raise Hl7Error("no placer order number (our request id) in OBR-2 or ORC-2")
    request_fhir_id = fhir.to_fhir_id(placer)
    subject = {"reference": f"Patient/{request_fhir_id}"}
    report_id = _ID.sub("-", (_field(obr, 3).split(enc[0])[0].strip() or f"{placer}-report"))[:64]
    # OBR-24 diagnostic service section: RAD (and its kin) is imaging (DEV-348); else laboratory.
    imaging = _field(obr, 24).split(enc[0])[0].strip().upper() in IMAGING_SECTIONS
    report: dict[str, Any] = {
        "resourceType": "DiagnosticReport",
        "id": report_id,
        "category": [fhir.IMAGING_REPORT_CATEGORY if imaging else fhir.LAB_REPORT_CATEGORY],
        "status": _status(_field(obr, 25), "OBR-25"),
        "subject": subject,
        "basedOn": [{"reference": f"ServiceRequest/{request_fhir_id}"}],
    }
    code = _concept(_field(obr, 4), enc)
    if code:
        report["code"] = code
    after_obr = segs[segs.index(obr) + 1:]
    notes = [_unescape(_field(s, 3), enc).strip() for s in after_obr if s[0] == "NTE"]
    notes = [n for n in notes if n]
    if notes:
        report["conclusion"] = " ".join(notes)[:2000]
    observations = []
    worst = -1  # the report's overall rating: -1 not stated, 0 normal, 1 abnormal, 2 critical
    forms = []
    plain = []
    for obx in (s for s in after_obr if s[0] == "OBX"):
        if _field(obx, 2).strip().upper() == "ED":
            # ED = source^type^subtype^encoding^data: a PDF report as base64 (DEV-349)
            ed_parts = _field(obx, 5).split(enc[0])
            if len(ed_parts) >= 5 and ed_parts[2].upper() == "PDF" and \
                    ed_parts[3].upper() == "BASE64":
                test_parts = _field(obx, 3).split(enc[0])
                title = _unescape(test_parts[1] if len(test_parts) > 1 else "", enc).strip()
                title = title or "report"
                forms.append({"contentType": "application/pdf", "data": ed_parts[4].strip(),
                              "title": (title if title.lower().endswith(".pdf")
                                        else title + ".pdf")[:100]})
            continue
        plain.append(obx)
    if forms:
        report["presentedForm"] = forms
    for i, obx in enumerate(plain, start=1):
        obs: dict[str, Any] = {
            "resourceType": "Observation",
            "id": f"{report_id}-v{i}"[:64],
            "category": [fhir.IMAGING_VALUE_CATEGORY if imaging else fhir.LAB_VALUE_CATEGORY],
            "status": _status(_field(obx, 11), "OBX-11"),
            "subject": subject,
        }
        test = _concept(_field(obx, 3), enc)
        if test:
            obs["code"] = test
        raw_value = _unescape(_field(obx, 5), enc).strip()
        kind = _field(obx, 2).strip().upper()
        number = _number(raw_value) if kind in ("NM", "SN") else None
        unit = _unescape(_field(obx, 6).split(enc[0])[0], enc).strip()
        codings = []
        if number is not None:
            obs["valueQuantity"] = {"value": number, **({"unit": unit[:40]} if unit else {})}
        elif raw_value:
            # A value the lab says is a number but is not one (GHE-08 AT23, DEV-868): kept as the
            # lab wrote it, with its unit so it is never shown bare, and marked so that no
            # priority is worked out from it.
            shown = raw_value
            if unit and kind in ("NM", "SN") and len(raw_value) + len(unit) < 40:
                shown = f"{raw_value} {unit}"        # a filed text value is 40 characters at most
            obs["valueString"] = shown[:80]
            if kind in ("NM", "SN"):
                codings.append((1, {"system": fhir.UNREAD_SYSTEM, "code": "value"}))
        span = _field(obx, 7).strip()
        rng = _RANGE.match(span)
        bound = _BOUND.match(span)
        if rng:
            low, high = _number(rng.group(1)), _number(rng.group(2))
            obs["referenceRange"] = [{"low": {"value": low}, "high": {"value": high}}]
        elif bound and number is not None:      # "<5" or ">2": one end only
            end = "high" if bound.group(1) == "<" else "low"
            obs["referenceRange"] = [{end: {"value": _number(bound.group(2))}}]
        elif span:
            # A normal range in no form we read: not dropped silently, it is marked (DEV-868).
            codings.append((1, {"system": fhir.UNREAD_SYSTEM, "code": "range"}))
        for raw_flag in _field(obx, 8).split(enc[1]):
            sent = raw_flag.split(enc[0])[0].strip()
            if not sent:
                continue
            flag = FLAGS.get(sent.upper())
            if flag is None:
                # Not one we know: carried through, so the message is held rather than "normal".
                codings.append((1, {"system": fhir.HL7_FLAG_SYSTEM, "code": sent[:20]}))
                continue
            rank = 2 if flag in ("HH", "LL", "AA") else (0 if flag == "N" else 1)
            worst = max(worst, rank)
            codings.append((0 if rank == 2 else 2, {"system": fhir.INTERPRETATION_SYSTEM,
                                                    "code": flag}))
        if codings:                      # critical first, then unknown, so neither is cut off
            obs["interpretation"] = [{"coding": [c]} for _, c in
                                     sorted(codings, key=lambda pair: pair[0])[:3]]
        observations.append(obs)
    if worst >= 0:      # a message that flags nothing is "not rated", never "normal"
        report["conclusionCode"] = [{"coding": [{
            "system": fhir.INTERPRETATION_SYSTEM,
            "code": ("N", "A", "AA")[worst]}]}]       # AA: critical (CRIT is no code, DEV-424)
    if not observations:
        return report
    report["result"] = [{"reference": f"Observation/{o['id']}"} for o in observations]
    return fhir.collection(report, observations)


# ------------------------------------------------- acknowledgements (T-26, DEV-850)
# An HL7 v2 acknowledgement from Zoiko says the message ARRIVED and was stored (enhanced mode
# "commit accept", CA), never that it was accepted clinically: that is a clinician's review, which
# no transport answer can stand in for. So Zoiko never answers AA (application accept). CE: Zoiko
# could not store it now, send it again; CR: refused (for example a delivery id reused with other
# content), do not send it again unchanged. The text is fixed; nothing from the message is repeated
# except its own control id, cleaned. GHE-13 T-26.
ACK_MEDIA_TYPE = "x-application/hl7-v2+er7"
COMMIT_ACCEPT, COMMIT_ERROR, COMMIT_REJECT = "CA", "CE", "CR"
ACK_TEXT = {COMMIT_ACCEPT: "Received and stored. Not reviewed by a clinician.",
            COMMIT_ERROR: "Not stored. Send the message again.",
            COMMIT_REJECT: "Not stored. Do not send this message again unchanged."}


def commit_code(status: int) -> str:
    """The acknowledgement code for the HTTP status of the intake's answer."""
    if 200 <= status < 300:
        return COMMIT_ACCEPT
    return COMMIT_ERROR if status == 429 or status >= 500 else COMMIT_REJECT
_CONTROL_ID = re.compile(r"[^A-Za-z0-9.\-_]")


def message_type(text: str) -> str:
    """MSH-9 as "TYPE^EVENT" ("ORU^R01", "ACK" ...), or "" when the text is not HL7 v2."""
    try:
        msh = parse(text)[0]
    except Hl7Error:
        return ""
    enc = _field(msh, 2) or "^~\\&"
    return "^".join(p for p in _field(msh, 9).split(enc[0])[:2] if p)


def is_ack(text: str) -> bool:
    return message_type(text).split("^")[0] == "ACK"


def control_id(text: str) -> str:
    """MSH-10, the sender's id for this message, cleaned (letters, digits, . - _; 64 at most)."""
    try:
        return _CONTROL_ID.sub("", _field(parse(text)[0], 10))[:64]
    except Hl7Error:
        return ""


def ack(text: str, code: str, own_id: str, now: dt.datetime) -> str:
    """The HL7 v2 acknowledgement of `text`: a transport receipt only (CA, CE or CR, never AA). The
    sender and receiver of the original swap places; its version and processing id are kept."""
    if code not in ACK_TEXT:
        raise ValueError("an acknowledgement is CA, CE or CR: Zoiko never acknowledges clinically")
    try:
        msh = parse(text)[0]
    except Hl7Error:
        msh = ["MSH"]

    def clean(n: int, size: int) -> str:
        return _CONTROL_ID.sub("", _field(msh, n))[:size]

    trigger = message_type(text).split("^")[1:2]
    kind = f"ACK^{trigger[0]}^ACK" if trigger else "ACK"
    header = ["MSH", "^~\\&", clean(5, 20), clean(6, 20), clean(3, 20), clean(4, 20),
              now.strftime("%Y%m%d%H%M%S"), "", kind, _CONTROL_ID.sub("", own_id)[:64],
              clean(11, 1) or "P", clean(12, 8) or "2.5.1"]
    msa = ["MSA", code, control_id(text), ACK_TEXT[code]]
    return "|".join(header) + "\r" + "|".join(msa) + "\r"
