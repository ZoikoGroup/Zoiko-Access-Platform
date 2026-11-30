import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { ApiError, getFamily, requestFamily, withdrawFamily, type FamilyRow } from "../api";
import { Card, Pill } from "../ui";

// Keys only: the words are looked up when the screen is drawn, in the chosen language.
const RELATIONSHIP: Record<string, MessageKey> = {
  parent: "family.rel.parent", guardian: "family.rel.guardian", caregiver: "family.rel.caregiver",
  lpa_attorney: "family.rel.attorney", court_deputy: "family.rel.deputy",
};

const SCOPE_WORDS: Record<string, MessageKey> = {
  appointments: "family.scope.appointments", messages: "family.scope.messages",
  referrals: "family.scope.referrals", insurance: "family.scope.insurance",
  notes: "family.scope.notes",
};
/** What the clinic allowed this person to do, in words. */
const allowed = (scopes?: string[]) => {
  const list = (scopes ?? []).map((c) => SCOPE_WORDS[c]).filter(Boolean).map((k) => t(k));
  return list.length ? t("family.allows", { list: list.join(", ") }) : t("family.allowsNothing");
};

function Row({ f, onChanged }: { f: FamilyRow; onChanged: () => Promise<void> }) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  async function end() {
    setBusy(true);
    try { await withdrawFamily(f.id); await onChanged(); } finally { setBusy(false); setAsking(false); }
  }
  const waiting = f.status === "proposed" || f.status === "proof_required" || f.status === "approval_pending";
  const paused = f.status === "suspended";
  const until = f.valid_until ? ` ${t("family.lastsUntil", { date: f.valid_until.slice(0, 10) })}` : "";
  return (
    <div className="appt">
      <div className="info">
        <b>{f.name || t("family.member")}</b>
        <small>{RELATIONSHIP[f.relationship] ? t(RELATIONSHIP[f.relationship]) : f.relationship}{f.birth_date ? `, ${t("family.born", { date: f.birth_date })}` : ""}</small>
        <small>{f.status === "proof_required" ? t("family.proofRequired")
          : f.status === "approval_pending" ? t("family.approvalPending")
          : waiting ? t("family.waitingProof")
          : paused ? t("family.paused")
          : `${allowed(f.scopes)}${until} ${t("family.otherNotShared")}`}</small>
      </div>
      <Pill kind={waiting ? "warn" : paused ? "bad" : "ok"}>{waiting ? t("family.waitingClinic") : paused ? t("family.pausedPill") : t("family.approved")}</Pill>
      {!asking && <button className="btn ghost" onClick={() => setAsking(true)}>{waiting ? t("family.withdraw") : t("family.stopActing")}</button>}
      {asking && (
        <span>
          <button className="btn" disabled={busy} onClick={() => void end()}>{waiting ? t("family.yesWithdraw") : t("family.yesStop")}</button>{" "}
          <button className="btn ghost" onClick={() => setAsking(false)}>{t("family.keepIt")}</button>
        </span>
      )}
    </div>
  );
}

function AddForm({ onAdded }: { onAdded: () => Promise<void> }) {
  const [relationship, setRelationship] = useState("parent");
  const [name, setName] = useState("");
  const [birth, setBirth] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(""); setDone(false);
    try { await requestFamily({ relationship, name, birth_date: birth }); setName(""); setBirth(""); setDone(true); await onAdded(); }
    catch (err) {
      setError(err instanceof ApiError && err.status === 409
        ? t("family.tooMany")
        : err instanceof ApiError && err.status === 422
          ? t("family.checkDetails")
          : err instanceof ApiError && err.status === 403
            ? t("family.onlyPatients")
            : err instanceof Error ? err.message : t("family.couldNotSend"));
    } finally { setBusy(false); }
  }

  return (
    <form className="profile-form" onSubmit={(e) => void submit(e)}>
      <label>{t("family.whoLabel")}
        <select value={relationship} onChange={(e) => setRelationship(e.target.value)}>
          <option value="parent">{t("family.opt.parent")}</option>
          <option value="guardian">{t("family.opt.guardian")}</option>
          <option value="caregiver">{t("family.opt.caregiver")}</option>
          <option value="lpa_attorney">{t("family.opt.attorney")}</option>
          <option value="court_deputy">{t("family.opt.deputy")}</option>
        </select>
      </label>
      {(relationship === "lpa_attorney" || relationship === "court_deputy") && (
        <small>{t("family.adultNote")}</small>
      )}
      <label>{t("family.nameLabel")}
        <input value={name} maxLength={120} onChange={(e) => setName(e.target.value)} required />
      </label>
      <label>{t("family.birthLabel")}
        <input type="date" value={birth} onChange={(e) => setBirth(e.target.value)} required />
      </label>
      {error && <div className="error" role="alert">{error}</div>}
      {done && <div className="success" role="status">{t("family.requestSent")}</div>}
      <div><button className="btn" type="submit" disabled={busy || !name.trim() || !birth}>{busy ? t("rights.sending") : t("family.askToAdd")}</button></div>
    </form>
  );
}

export function Family({ onChanged }: { onChanged: () => Promise<void> }) {
  const [rows, setRows] = useState<FamilyRow[] | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try { setRows(await getFamily()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function changed() { await load(); await onChanged(); }

  const approved = (rows ?? []).filter((f) => f.status === "active" || f.status === "suspended");
  const waiting = (rows ?? []).filter((f) => ["proposed", "proof_required", "approval_pending"].includes(f.status));
  return (
    <>
      <div className="hero"><div>
        <h1>{t("family.title")}</h1>
        <p>{t("family.lead")}</p>
      </div></div>
      {error && <div className="error">{error}</div>}
      <div className="grid">
        <Card title={t("family.actFor", { count: approved.length })}>
          {rows === null ? <div className="empty">{t("common.loading")}</div> : approved.length === 0
            ? <div className="empty">{t("family.nobody")}</div>
            : approved.map((f) => <Row key={f.id} f={f} onChanged={changed} />)}
        </Card>
        {waiting.length > 0 && (
          <Card title={t("family.waitingCount", { count: waiting.length })}>
            {waiting.map((f) => <Row key={f.id} f={f} onChanged={changed} />)}
          </Card>
        )}
        <Card title={t("family.addTitle")}><AddForm onAdded={changed} /></Card>
      </div>
    </>
  );
}
