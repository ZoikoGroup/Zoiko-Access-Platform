import { useCallback, useEffect, useState } from "react";
import { t } from "@shared/i18n";
import { OlderButton, usePagedList } from "@shared/paging";
import type { MessageKey } from "@shared/locales/en";
import { listWaitlistPage, removeFromWaitlist, setWaitlistPriority, type Staff, getWaitRules, setWaitRule, type WaitRules, type WaitServiceRule } from "../api";
import type { WaitingRow } from "../types";
import { Card, Patient, Pill, Table } from "../ui";
import { NoStaff } from "./Appointments";

const LEVELS: Record<number, MessageKey> = {
  0: "ops.waitlist.levelRoutine",
  1: "ops.waitlist.levelPriority",
  2: "ops.waitlist.levelUrgent",
};
/** Why someone is above routine: a code from this list, never free text (what staff would type is
 * health information). Must match PriorityReason in backend/modules/waitlist/models.py (DEV-366). */
const REASONS: Record<string, MessageKey> = {
  clinical_urgency: "ops.waitlist.reasonUrgency",
  clinic_cancelled: "ops.waitlist.reasonClinicCancelled",
  long_wait: "ops.waitlist.reasonLongWait",
  access_needs: "ops.waitlist.reasonAccess",
  other: "ops.waitlist.reasonOther",
};

/** Staff move someone up the queue. A level above routine needs a reason from the list. */
function Ranking({ row, onDone }: { row: WaitingRow; onDone: () => void }) {
  const [open, setOpen] = useState(false);
  const [level, setLevel] = useState<0 | 1 | 2>(row.priority ?? 0);
  const [reason, setReason] = useState(row.priority_reason ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function save() {
    setBusy(true); setError("");
    try { await setWaitlistPriority(row.id, level, level > 0 ? reason : ""); setOpen(false); onDone(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  if (!open) return <button className="btn ghost" onClick={() => setOpen(true)}>{t("ops.waitlist.setPriority")}<span className="sr-only"> ({row.service.name})</span></button>;
  return (
    <span>
      <select value={level} onChange={(e) => setLevel(Number(e.target.value) as 0 | 1 | 2)} aria-label={t("ops.waitlist.priorityAria")}>
        {[0, 1, 2].map((n) => <option key={n} value={n}>{t(LEVELS[n])}</option>)}
      </select>{" "}
      {level > 0 && (
        <select value={reason} onChange={(e) => setReason(e.target.value)} aria-label={t("ops.waitlist.reasonPriorityAria")}>
          <option value="">{t("ops.waitlist.chooseReason")}</option>
          {Object.entries(REASONS).map(([code, key]) => <option key={code} value={code}>{t(key)}</option>)}
        </select>
      )}{" "}
      <button className="btn" disabled={busy || (level > 0 && !reason)} onClick={() => void save()}>{t("ops.settings.save")}</button>{" "}
      <button className="btn ghost" onClick={() => setOpen(false)}>{t("ops.services.cancel")}</button>
      {error && <small className="error" role="alert" style={{ display: "block" }}>{error}</small>}
    </span>
  );
}

const getEntries = (p: { entries: WaitingRow[] }) => p.entries;
const entryKey = (e: WaitingRow) => e.id;

/** Who is waiting for each service, most urgent then longest first. Patients appear as ids (names are not stored). */
function ServiceRule({ rule, canSet, onSaved }: { rule: WaitServiceRule; canSet: boolean; onSaved: (r: WaitRules) => void }) {
  const [hours, setHours] = useState(rule.hours === null ? "" : String(rule.hours));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { setHours(rule.hours === null ? "" : String(rule.hours)); }, [rule.hours]);
  const n = Number(hours);
  const valid = hours !== "" && Number.isInteger(n) && n >= 1 && n <= 168;
  async function save(value: number | null) {
    setBusy(true); setError("");
    try { onSaved(await setWaitRule(rule.id, value)); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <div className="appt">
      <div className="info">
        <b>{rule.name} {rule.hours === null ? <Pill kind="info">{t("ops.waitlist.followsClinic")}</Pill> : <Pill kind="ok">{t("ops.waitlist.ownRule")}</Pill>}</b>
        <small>{t(rule.effective_hours === 1 ? "ops.waitlist.hoursToUseOne" : "ops.waitlist.hoursToUseMany", { n: rule.effective_hours })}</small>
        {error && <div className="error" role="alert">{error}</div>}
      </div>
      {canSet && (
        <form className="row" onSubmit={(e) => { e.preventDefault(); void save(n); }}>
          <input type="number" min={1} max={168} value={hours} onChange={(e) => setHours(e.target.value)}
            aria-label={t("ops.waitlist.hoursAria", { name: rule.name })} placeholder={t("ops.waitlist.hoursPh")} style={{ width: 110 }} />
          <button className="btn" type="submit" disabled={busy || !valid || n === rule.hours}>{t("profile.save")}</button>
          <button className="btn ghost" type="button" disabled={busy || rule.hours === null} onClick={() => void save(null)}>{t("ops.waitlist.followClinic")}</button>
        </form>
      )}
    </div>
  );
}

function ServiceRules() {
  const [rules, setRules] = useState<WaitRules | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    getWaitRules().then(setRules).catch((e: unknown) => setError(e instanceof Error ? e.message : t("ops.waitlist.couldNotLoadRules")));
  }, []);
  return (
    <Card title={t("ops.waitlist.rulesTitle")}
      sub={rules ? `${t("ops.waitlist.clinicRule", { n: rules.clinic_hours })} ${rules.can_set ? t("ops.waitlist.serviceCanOwn") : t("ops.waitlist.onlyAdmin")}` : undefined}>
      {error && <div className="error" role="alert">{error}</div>}
      {rules === null ? <div className="empty">{error ? t("ops.waitlist.couldNotLoadShort") : t("common.loading")}</div>
        : rules.services.length === 0 ? <div className="empty">{t("ops.waitlist.noServices")}</div>
        : rules.services.map((s) => <ServiceRule key={s.id} rule={s} canSet={rules.can_set} onSaved={setRules} />)}
    </Card>
  );
}

export function WaitingList({ staff }: { staff: Staff | null }) {
  const { rows, applyFirst, loadOlder, hasMore, busy: moreBusy, error: moreError } = usePagedList(listWaitlistPage, getEntries, entryKey);
  const [asking, setAsking] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    if (!staff) return;
    try { applyFirst(await listWaitlistPage()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("ops.waitlist.couldNotLoad")); }
  }, [staff, applyFirst]);

  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 15_000);
    return () => clearInterval(timer);
  }, [load]);

  async function remove(id: string) {
    setBusy(id); setError("");
    try { await removeFromWaitlist(id); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(""); setAsking(""); }
  }

  if (!staff) return <NoStaff />;
  const list = rows ?? [];
  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.nav.waitlist")}</h1>
        <p>{t("ops.waitlist.lead")}</p>
      </div></div>
      {error && <div className="error">{error}</div>}
      <div className="grid">
        <Card title={t("ops.waitlist.waitingTitle", { count: list.length })} sub={t("ops.waitlist.waitingSub")}>
          {rows === null ? <div className="empty">{t("common.loading")}</div> : (
            <Table headers={[t("ops.services.colService"), t("ops.waitlist.colPlace"), t("ops.lists.colPatient"), t("ops.waitlist.colSince"), t("ops.services.colStatus"), t("ops.services.colActions")]}
              empty={t("ops.waitlist.empty")}
              rows={list.map((e) => [
                e.service.name, `#${e.place}`,
                <span key="p">
                  <Patient name={e.patient_name} id={e.patient} />
                  {e.from_referral && <small style={{ display: "block" }}><Pill kind="info">{t("ops.waitlist.fromReferral")}</Pill></small>}
                  {(e.priority ?? 0) > 0 && (
                    <small style={{ display: "block" }}>
                      <Pill kind={e.priority === 2 ? "bad" : "warn"}>{t(LEVELS[e.priority ?? 0])}</Pill> {REASONS[e.priority_reason ?? ""] ? t(REASONS[e.priority_reason ?? ""]) : ""}
                    </small>
                  )}
                </span>,
                e.joined_at.slice(0, 10),
                <span key="s">
                  {e.state === "offered"
                    ? <Pill kind="ok">{t("ops.waitlist.toldTimeOpened")}</Pill>
                    : <Pill kind="warn">{t("ops.waitlist.waitingPill")}</Pill>}
                  {(e.priority ?? 0) > 0 && (
                    <small style={{ display: "block" }}>
                      <Pill kind={e.priority === 2 ? "bad" : "warn"}>{t(LEVELS[e.priority ?? 0])}</Pill> {e.priority_reason}
                    </small>
                  )}
                </span>,
                <span key="a">
                  <Ranking row={e} onDone={() => void load()} />{" "}
                  {asking !== e.id && (
                    <button className="btn ghost" onClick={() => setAsking(e.id)}>{t("ops.services.remove")}</button>
                  )}
                  {asking === e.id && (
                    <>
                      <button className="btn" disabled={busy === e.id} onClick={() => void remove(e.id)}>{t("ops.waitlist.yesRemove")}</button>{" "}
                      <button className="btn ghost" onClick={() => setAsking("")}>{t("ops.appts.keep")}</button>
                    </>
                  )}
                </span>,
              ])} />
          )}
          <OlderButton hasMore={hasMore} busy={moreBusy} error={moreError} label={t("common.showOlderEntries")} onMore={loadOlder} />
        </Card>
        <ServiceRules />
      </div>
    </>
  );
}
