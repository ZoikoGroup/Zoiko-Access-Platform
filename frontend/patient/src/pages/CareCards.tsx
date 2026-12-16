import { useCallback, useEffect, useState } from "react";
import { getMyCareHandoffs, getMyCarePlans, getMyEmergencyAccess, getMyPrescriptions, markMyTaskDone, type MyCarePlan, type MyHandoff, type MyPrescription } from "../api";
import { Card, Pill } from "../ui";
import { t, formatWhen } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const DISPENSED: Record<string, MessageKey> = { dispensed: "care.dispensed", partly_dispensed: "care.partlyDispensed", not_dispensed: "care.notDispensed" };

/** My medicines (DEV-385), my care plans (DEV-386) and who is looking after me (DEV-380). */
export function CareCards() {
  const [meds, setMeds] = useState<MyPrescription[] | null>(null);
  const [plans, setPlans] = useState<MyCarePlan[] | null>(null);
  const [handoffs, setHandoffs] = useState<MyHandoff[]>([]);
  const [held, setHeld] = useState(false);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    const m = await getMyPrescriptions().catch(() => ({ prescriptions: [], held: null }));
    const p = await getMyCarePlans().catch(() => ({ plans: [], held: null }));
    setMeds(m.prescriptions);
    setPlans(p.plans);
    setHeld(Boolean(m.held || p.held));     // identity not checked yet (DEV-671)
    setHandoffs(await getMyCareHandoffs().catch(() => []));
  }, []);
  useEffect(() => { void load(); }, [load]);
  async function done(id: string) {
    setError("");
    try { await markMyTaskDone(id); await load(); } catch (e) { setError(e instanceof Error ? e.message : t("care.couldNotSave")); }
  }
  return (
    <>
      {error && <div className="error" role="alert">{error}</div>}
      {held && <div className="notice" role="status">{t("care.heldUnverified")}</div>}
      {handoffs.length > 0 && (
        <Card title={t("care.whoLooksAfter")}>
          {handoffs.map((h, i) => (
            <p key={i}><b>{h.now_with}</b> {h.kind === "discharge" && h.start_date ? t("care.takesOver", { date: h.start_date }) : t("care.lookingSince", { since: h.since ? new Date(h.since).toLocaleDateString() : t("care.recently") })}</p>
          ))}
        </Card>
      )}
      <Card title={t("care.medicines", { n: meds?.length ?? 0 })} sub={t("care.medicinesSub")}>
        {meds === null ? <div className="empty">{t("common.loading")}</div> : meds.length === 0 ? <div className="empty">{t("care.noPrescriptions")}</div> : meds.map((m) => (
          <div key={m.id} className="appt">
            <div className="info">
              <b>{m.medicine} <small>({m.quantity})</small>{m.fulfilment && <> <Pill kind={m.fulfilment === "dispensed" ? "ok" : "warn"}>{DISPENSED[m.fulfilment] ? t(DISPENSED[m.fulfilment]) : m.fulfilment}</Pill></>}</b>
              <small>{m.pharmacy ? t("care.sentTo", { pharmacy: m.pharmacy }) : t("care.notSentYet")}</small>
            </div>
          </div>
        ))}
      </Card>
      {(plans ?? []).map((p) => (
        <Card key={p.id} title={t("care.plan", { title: p.title })} sub={t("care.asWritten")}>
          <ul>{p.goals.map((g, i) => <li key={i}>{g}</li>)}</ul>
          {p.tasks.filter((task) => task.status !== "cancelled").map((task) => (
            <div key={task.id} className="appt">
              <div className="info">
                <b>{task.title} <Pill kind={task.status === "done" ? "ok" : task.overdue ? "bad" : "warn"}>{task.status === "done" ? t("care.done") : task.overdue ? t("care.overdue") : t("care.toDo")}</Pill></b>
                <small>{task.owner_kind === "patient" ? t("care.yours") : t("care.willDo", { who: task.owner_name || t("care.theClinic") })}{task.due_on ? ` · ${t("care.by", { date: task.due_on })}` : ""}</small>
              </div>
              {task.owner_kind === "patient" && task.status === "open" && <button className="btn ghost" onClick={() => void done(task.id)}>{t("care.iHaveDone")}</button>}
            </div>
          ))}
        </Card>
      ))}
    </>
  );
}

/** Emergency access to my record (DEV-379): who, when and why. */
export function EmergencyUses() {
  const [rows, setRows] = useState<{ doctor: string; reason: string; started_at: string; reviewed: boolean }[] | null>(null);
  useEffect(() => { getMyEmergencyAccess().then(setRows).catch(() => setRows([])); }, []);
  if (!rows || rows.length === 0) return null;
  return (
    <Card title={t("care.emergencyTitle")} sub={t("care.emergencySub")}>
      {rows.map((r, i) => (
        <p key={i}><b>{r.doctor}</b>, {formatWhen(r.started_at)}: {r.reason}. {r.reviewed ? <Pill kind="ok">{t("care.reviewed")}</Pill> : <Pill kind="warn">{t("care.waitingReview")}</Pill>}</p>
      ))}
    </Card>
  );
}
