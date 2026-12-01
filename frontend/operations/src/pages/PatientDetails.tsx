import { useEffect, useState } from "react";
import { ApiError, getDisclosures, getProfile, saveProfile, type DisclosureLine } from "../api";
import { Card } from "../ui";
import { t } from "@shared/i18n";

const KIND = { referral: "Referral", request: "Request to a partner", claim: "Claim to a payer" };
const STAGE = { sent: "sent", released: "details released, the patient agreed", withdrawn: "agreement taken back" };

/** What left this clinic about the patient, as written down at the time (DEV-352). Loaded only when
 * asked, because each look is recorded. Clinic administrators only. */
function SentElsewhere({ person }: { person: string }) {
  const [lines, setLines] = useState<DisclosureLine[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { setLines(null); setError(""); }, [person]);
  async function look() {
    setBusy(true); setError("");
    try { setLines(await getDisclosures(person)); }
    catch (e) {
      setError(e instanceof ApiError && e.code === "POLICY_DENIED"
        ? "Only your clinic administrators can see this."
        : e instanceof Error ? e.message : "Could not load");
    } finally { setBusy(false); }
  }
  return (
    <div style={{ marginTop: 16 }}>
      <button type="button" className="btn ghost" disabled={busy} onClick={() => void look()}>Show what was sent to other organizations</button>
      {error && <div className="error" role="alert">{error}</div>}
      {lines !== null && (lines.length === 0 ? <p>Nothing has been recorded as sent.</p> : (
        <ul>
          {lines.map((l) => (
            <li key={l.id}>
              <b>{KIND[l.kind]}</b> to {l.to || "another organization"}: {STAGE[l.stage]}
              <small> · {new Date(l.at).toLocaleString()}{l.by ? ` · by ${l.by}` : ""}</small>
            </li>
          ))}
        </ul>
      ))}
    </div>
  );
}

/** Staff enter or correct a patient's name, birth date and phone. The details are stored encrypted. */
export function PatientDetails({ person, onClose, onSaved }: {
  person: string; onClose: () => void; onSaved: () => void;
}) {
  const [name, setName] = useState("");
  const [birth, setBirth] = useState("");
  const [phone, setPhone] = useState("");
  const [ready, setReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    let live = true;
    setReady(false); setError("");
    getProfile(person)
      .then((p) => { if (live) { setName(p.name); setBirth(p.birth_date); setPhone(p.phone); setReady(true); } })
      .catch((e) => { if (live) setError(e instanceof Error ? e.message : t("ops.pdetails.couldNotLoad")); });
    return () => { live = false; };
  }, [person]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try { await saveProfile(person, { name, birth_date: birth, phone }); onSaved(); }
    catch (err) {
      setError(err instanceof Error && err.message.includes("Validation")
        ? t("ops.pdetails.validationError")
        : err instanceof Error ? err.message : t("ops.pdetails.couldNotSave"));
    } finally { setBusy(false); }
  }

  return (
    <Card title={t("ops.pdetails.title")} sub={t("ops.pdetails.sub")}>
      <form className="add-form" onSubmit={(e) => void submit(e)}>
        <label>{t("ops.pdetails.fullName")}
          <input value={name} maxLength={120} onChange={(e) => setName(e.target.value)} required disabled={!ready} />
        </label>
        <label>{t("ops.matches.detailBirthDate")}
          <input type="date" value={birth} onChange={(e) => setBirth(e.target.value)} disabled={!ready} />
        </label>
        <label>{t("ops.matches.detailPhone")}
          <input value={phone} maxLength={20} onChange={(e) => setPhone(e.target.value)} disabled={!ready} />
        </label>
        {error && <div className="error" role="alert">{error}</div>}
        <div>
          <button className="btn" type="submit" disabled={busy || !ready || !name.trim()}>{busy ? t("ops.pdetails.saving") : t("ops.pdetails.saveDetails")}</button>{" "}
          <button className="btn ghost" type="button" onClick={onClose}>{t("ops.appts.close")}</button>
        </div>
      </form>
      <SentElsewhere person={person} />
    </Card>
  );
}
