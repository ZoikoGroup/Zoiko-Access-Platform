import { useCallback, useEffect, useState } from "react";
import { getHandoffs, getPatients, handoffStep, offerHandoff, type Handoff, type HandoffData } from "../api";
import type { PatientRow } from "../types";
import { Card, Pill, type PillKind } from "../ui";
import { t, formatWhen } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const STATE: Record<Handoff["state"], { text: MessageKey; kind: PillKind }> = {
  offered: { text: "clin.hand.offered", kind: "warn" },
  accepted: { text: "clin.hand.accepted", kind: "ok" },
  declined: { text: "clin.hand.declined", kind: "bad" },
  timed_out: { text: "clin.hand.timedOut", kind: "bad" },
  cancelled: { text: "clin.hand.cancelled", kind: "info" },
};
const when = (iso: string) => formatWhen(iso);
const LEFT = "recipient_left";          // the server's code, not somebody's words (DEV-588)
const LAPSED = "recipient_lapsed";      // likewise (DEV-605)

/** Hand a patient's care to a named colleague, who accepts or declines (DEV-380, DEV-383). */
export function Handoffs() {
  const [data, setData] = useState<HandoffData | null>(null);
  const [patients, setPatients] = useState<PatientRow[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [reason, setReason] = useState<Record<string, string>>({});
  const [form, setForm] = useState({ person: "", to: "", fallback: "", kind: "care", note: "", start_date: "", safeguarding_contact: "" });
  const load = useCallback(async () => {
    try { setData(await getHandoffs()); setError(""); } catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, []);
  useEffect(() => { void load(); getPatients().then(setPatients).catch(() => undefined); }, [load]);
  async function run(work: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await work(); await load(); }
    catch (e) {
      const code = (e as { code?: string; fields?: string[] }).code;
      setError(code === "POLICY_DENIED" ? t("clin.hand.notAllowed")
        : code === "VALIDATION_FAILED" ? t("clin.hand.checkForm")
        : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  async function send(e: React.FormEvent) {
    e.preventDefault();
    await run(async () => { await offerHandoff(form); setForm({ ...form, note: "" }); });
  }
  return (
    <>
      <div className="hero"><div>
        <h1>{t("clin.hand.title")}</h1>
        <p>{t("clin.hand.intro")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        <Card title={t("clin.hand.offeredToYou", { n: data?.incoming.length ?? 0 })}>
          {data === null ? <div className="empty">{t("common.loading")}</div> : data.incoming.length === 0 ? <div className="empty">{t("clin.hand.nothingWaiting")}</div> : data.incoming.map((h) => (
            <div key={h.id} className="appt">
              <div className="info">
                <b>{t("clin.hand.fromLine", { patient: h.patient_name || t("clin.hand.aPatient"), from: h.from_name ?? "" })} {h.kind === "discharge" && <Pill kind="info">{t("clin.hand.dischargePill")}</Pill>}{h.kind === "result" && <Pill kind="warn">{t("clin.hand.resultPill")}</Pill>}</b>
                <small>{h.note}</small>
                {h.kind === "discharge" && <small>{t("clin.hand.careStartsLine", { date: h.start_date ?? "", contact: h.safeguarding_contact ?? "" })}</small>}
                <small>{t("clin.hand.answerBy", { when: when(h.due_at) })}</small>
              </div>
              <div className="row">
                <button className="btn" disabled={busy} onClick={() => void run(() => handoffStep(h.id, "accept"))}>{t("clin.hand.accept")}</button>
                <input aria-label={t("clin.hand.reasonFor", { name: h.patient_name ?? "" })} placeholder={t("clin.hand.reasonPh")} value={reason[h.id] ?? ""} maxLength={200}
                  onChange={(e) => setReason({ ...reason, [h.id]: e.target.value })} />
                <button className="btn ghost" disabled={busy || (reason[h.id] ?? "").trim().length < 3}
                  onClick={() => void run(() => handoffStep(h.id, "decline", { reason: reason[h.id] }))}>{t("clin.hand.decline")}</button>
              </div>
            </div>
          ))}
        </Card>
        <Card title={t("clin.hand.handOver")}>
          <form className="add-form" onSubmit={(e) => void send(e)}>
            <label>{t("clin.hand.patient")}
              <select value={form.person} required onChange={(e) => setForm({ ...form, person: e.target.value })}>
                <option value="">{t("clin.hand.choose")}</option>
                {patients.map((p) => <option key={p.id} value={p.id}>{p.patient_name || p.id}</option>)}
              </select>
            </label>
            <label>{t("clin.hand.kind")}
              <select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>
                <option value="care">{t("clin.hand.kindCare")}</option><option value="discharge">{t("clin.hand.kindDischarge")}</option>
              </select>
            </label>
            <label>{t("clin.hand.to")}
              <select value={form.to} required onChange={(e) => setForm({ ...form, to: e.target.value })}>
                <option value="">{t("clin.hand.choose")}</option>
                {(data?.colleagues ?? []).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
            </label>
            <label>{t("clin.hand.fallback")}
              <select value={form.fallback} onChange={(e) => setForm({ ...form, fallback: e.target.value })}>
                <option value="">{t("clin.hand.none")}</option>
                {(data?.colleagues ?? []).filter((c) => c.id !== form.to).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
            </label>
            {form.kind === "discharge" && (
              <>
                <label>{t("clin.hand.careStarts")}<input type="date" required value={form.start_date} onChange={(e) => setForm({ ...form, start_date: e.target.value })} /></label>
                <label>{t("clin.hand.safeguarding")}<input required maxLength={120} placeholder={t("clin.hand.safeguardingPh")} value={form.safeguarding_contact} onChange={(e) => setForm({ ...form, safeguarding_contact: e.target.value })} /></label>
              </>
            )}
            <label>{t("clin.hand.note")}<input required maxLength={300} value={form.note} placeholder={t("clin.hand.notePh")} onChange={(e) => setForm({ ...form, note: e.target.value })} /></label>
            <div><button className="btn" type="submit" disabled={busy}>{t("clin.hand.offer")}</button></div>
          </form>
        </Card>
        <Card title={t("clin.hand.sentByYou", { n: data?.sent.length ?? 0 })}>
          {data && data.sent.length === 0 ? <div className="empty">{t("clin.hand.nothingSent")}</div> : data?.sent.map((h) => (
            <div key={h.id} className="appt">
              <div className="info">
                <b>{t("clin.hand.toLine", { patient: h.patient_name || t("clin.hand.aPatient"), to: h.to_name ?? "" })} <Pill kind={STATE[h.state].kind}>{t((h.state === "timed_out" || h.state === "declined") && h.decline_reason === LEFT ? "clin.hand.cameBack" : STATE[h.state].text)}</Pill></b>
                <small>{t("clin.hand.nowWith", { who: h.holder_name || t("clin.hand.you") })}{h.decline_reason === LEFT ? ` ${t("clin.hand.recipientLeft")}` : h.decline_reason === LAPSED ? ` ${t("clin.hand.recipientLapsed")}` : h.decline_reason ? ` ${t("clin.hand.reasonGiven", { reason: h.decline_reason })}` : ""}</small>
              </div>
              {h.state === "offered" && <button className="btn ghost" disabled={busy} onClick={() => void run(() => handoffStep(h.id, "cancel"))}>{t("clin.hand.withdraw")}</button>}
            </div>
          ))}
        </Card>
      </div>
    </>
  );
}
