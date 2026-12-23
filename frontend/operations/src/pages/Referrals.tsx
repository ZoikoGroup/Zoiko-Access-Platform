import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { StageList } from "@shared/StageList";
import { acknowledgeReferral, getReferralInbox, getReferralStages, listIncomingReferrals, setReferralInbox } from "../api";
import type { IncomingReferral, ReferralInbox } from "../types";
import { Card, Patient, Pill, Table, type PillKind } from "../ui";

const STATE: Record<IncomingReferral["state"], { textKey: MessageKey; kind: PillKind }> = {
  issued: { textKey: "ops.referrals.stateIssued", kind: "warn" },
  accepted: { textKey: "ops.referrals.stateAccepted", kind: "ok" },
  needs_info: { textKey: "ops.referrals.stateNeedsInfo", kind: "info" },
  declined: { textKey: "ops.referrals.stateDeclined", kind: "bad" },
};

function Receipt({ r, onDone }: { r: IncomingReferral; onDone: () => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const open = r.state === "issued" || r.state === "needs_info";
  async function mark() {
    setBusy(true); setError("");
    try { await acknowledgeReferral(r.id); await onDone(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  const stages = <StageList label={t("ops.referrals.thisReferral")} load={() => getReferralStages(r.id)} />;
  if (!open) return <span>{r.decision_reason}{stages}</span>;
  return (
    <span>
      {stages}
      {r.acknowledged_at
        ? <small>{t("ops.referrals.markedReceived", { date: r.acknowledged_at.slice(0, 10) })}</small>
        : <button className="btn ghost" disabled={busy} onClick={() => void mark()}>{t("ops.referrals.markReceived")}</button>}
      {r.decision_reason && <small style={{ display: "block" }}>{t("ops.referrals.doctorAsked", { reason: r.decision_reason })}</small>}
      {error && <small style={{ color: "var(--bad)", display: "block" }}>{error}</small>}
    </span>
  );
}

function WhoAnswers({ onChanged }: { onChanged: () => void }) {
  const [box, setBox] = useState<ReferralInbox | null>(null);
  const [owner, setOwner] = useState("");
  const [fallback, setFallback] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    void getReferralInbox().then((b) => { setBox(b); setOwner(b.owner?.id ?? ""); setFallback(b.fallback?.id ?? ""); })
      .catch((e) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
  }, []);

  async function save() {
    setBusy(true); setError(""); setNote("");
    try {
      const b = await setReferralInbox(owner, fallback);
      setBox(b); setNote(t("ops.referrals.inboxSaved")); onChanged();
    } catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }

  if (!box) return error ? <div className="error" role="alert">{error}</div> : null;
  return (
    <Card title={t("ops.referrals.whoAnswersTitle")} sub={t("ops.referrals.whoAnswersSub")}>
      {!box.owner && <div className="notice" role="status">{t("ops.referrals.nobodyNamed")}{box.can_manage ? t("ops.referrals.chooseDoctorBelow") : t("ops.referrals.askAdminName")}</div>}
      {box.owner && <p>{t("ops.referrals.answers")}<b>{box.owner.name || box.owner.id}</b>{box.fallback ? <>{t("ops.referrals.fallback")}<b>{box.fallback.name || box.fallback.id}</b></> : t("ops.referrals.noFallbackNamed")}</p>}
      {box.can_manage ? (
        <div className="form-row">
          <label>{t("ops.referrals.doctorWhoAnswers")}
            <select value={owner} onChange={(e) => setOwner(e.target.value)} aria-label={t("ops.referrals.doctorWhoAnswersAria")}>
              <option value="">{t("ops.referrals.chooseDoctor")}</option>
              {box.doctors.map((d) => <option key={d.id} value={d.id}>{d.name || d.id}</option>)}
            </select>
          </label>{" "}
          <label>{t("ops.referrals.fallbackLabel")}
            <select value={fallback} onChange={(e) => setFallback(e.target.value)} aria-label={t("ops.referrals.fallbackAria")}>
              <option value="">{t("ops.referrals.noFallback")}</option>
              {box.doctors.filter((d) => d.id !== owner).map((d) => <option key={d.id} value={d.id}>{d.name || d.id}</option>)}
            </select>
          </label>{" "}
          <button className="btn" disabled={busy || !owner} onClick={() => void save()}>{t("ops.settings.save")}</button>
        </div>
      ) : <small>{t("ops.settings.onlyAdminChange")}</small>}
      {error && <div className="error" role="alert">{error}</div>}
      {note && <div className="success" role="status">{note}</div>}
    </Card>
  );
}

const JOURNEY: Record<string, MessageKey> = {
  sent: "ops.referrals.jSent", acknowledged: "ops.referrals.jAcknowledged",
  needs_info: "ops.referrals.jNeedsInfo", accepted: "ops.referrals.jAccepted", declined: "ops.referrals.jDeclined",
};

export function Referrals() {
  const [rows, setRows] = useState<IncomingReferral[] | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try { setRows(await listIncomingReferrals()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("ops.referrals.couldNotLoad")); }
  }, []);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 10_000);
    return () => clearInterval(timer);
  }, [load]);

  const waiting = (rows ?? []).filter((r) => r.state === "issued").length;
  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.nav.referrals")}</h1>
        <p>{t("ops.referrals.lead")}{waiting > 0 ? t("ops.referrals.waitingDoctor", { count: waiting }) : ""}</p>
      </div></div>
      {error && <div className="error">{error}</div>}
      <div className="grid">
        <WhoAnswers onChanged={() => void load()} />
        {rows === null ? <div className="notice">{t("common.loading")}</div> : (
          <Card title={t("ops.referrals.incomingTitle", { count: rows.length })}>
            <Table headers={[t("ops.lists.colPatient"), t("ops.referrals.colForService"), t("ops.referrals.colFrom"), t("ops.referrals.colUrgency"), t("ops.referrals.colReason"), t("ops.services.colStatus"), t("ops.services.colDoctor"), t("ops.referrals.colReceipt")]}
              empty={t("ops.referrals.empty")}
              rows={rows.map((r) => [
                <Patient key="p" name={r.patient_name} id={r.patient} />,
                r.service.name,
                `${r.referrer.name} (${r.from_organization.name})`,
                <Pill key="u" kind={r.urgency === "urgent" ? "bad" : "info"}>{r.urgency}</Pill>,
                r.reason,
                <span key="s"><Pill kind={STATE[r.state].kind}>{t(STATE[r.state].textKey)}</Pill>
                  {r.lifecycle && <small style={{ display: "block" }} title={(r.timeline ?? []).map((s) => s.label).join(" → ")}>{r.lifecycle.label}</small>}
                  {r.escalated && <small style={{ display: "block", color: "var(--bad)" }}>{t("ops.referrals.escalatedHint")}</small>}
                  {r.state === "accepted" && r.on_waiting_list && <small style={{ display: "block" }}>{t("ops.referrals.onWaitingList")}</small>}
                  {r.state === "declined" && <small style={{ display: "block" }}>{t("ops.referrals.staysWith", { who: r.responsible.name || t("ops.referrals.sendingDoctor") })}</small>}
                  {r.journey && <small style={{ display: "block" }}>{t("ops.referrals.journeyStep", { step: JOURNEY[r.journey] ? t(JOURNEY[r.journey]) : r.journey })}</small>}</span>,
                r.owner ? (r.owner.name || r.owner.id) : <Pill key="o" kind="warn">{t("ops.referrals.nobodyNamedPill")}</Pill>,
                <Receipt key="d" r={r} onDone={load} />,
              ])} />
          </Card>
        )}
      </div>
    </>
  );
}
