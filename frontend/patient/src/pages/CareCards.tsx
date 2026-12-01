import { useCallback, useEffect, useState } from "react";
import { getMyCareHandoffs, getMyCarePlans, getMyEmergencyAccess, getMyPrescriptions, markMyTaskDone, type MyCarePlan, type MyHandoff, type MyPrescription } from "../api";
import { Card, Pill } from "../ui";

const DISPENSED: Record<string, string> = { dispensed: "Ready or collected", partly_dispensed: "Partly supplied", not_dispensed: "The pharmacy could not supply it" };

/** My medicines (DEV-385), my care plans (DEV-386) and who is looking after me (DEV-380). */
export function CareCards() {
  const [meds, setMeds] = useState<MyPrescription[] | null>(null);
  const [plans, setPlans] = useState<MyCarePlan[] | null>(null);
  const [handoffs, setHandoffs] = useState<MyHandoff[]>([]);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    setMeds(await getMyPrescriptions().catch(() => []));
    setPlans(await getMyCarePlans().catch(() => []));
    setHandoffs(await getMyCareHandoffs().catch(() => []));
  }, []);
  useEffect(() => { void load(); }, [load]);
  async function done(id: string) {
    setError("");
    try { await markMyTaskDone(id); await load(); } catch (e) { setError(e instanceof Error ? e.message : "Could not save"); }
  }
  return (
    <>
      {error && <div className="error" role="alert">{error}</div>}
      {handoffs.length > 0 && (
        <Card title="Who is looking after you">
          {handoffs.map((h, i) => (
            <p key={i}><b>{h.now_with}</b> {h.kind === "discharge" && h.start_date ? `takes over your care from ${h.start_date}.` : `has been looking after you since ${h.since ? new Date(h.since).toLocaleDateString() : "recently"}.`}</p>
          ))}
        </Card>
      )}
      <Card title={`My medicines (${meds?.length ?? 0})`} sub="Prescriptions your doctor sent to a pharmacy, and what the pharmacy says. Ask your doctor or pharmacist about how to take them.">
        {meds === null ? <div className="empty">Loading…</div> : meds.length === 0 ? <div className="empty">No prescriptions sent through Zoiko Access.</div> : meds.map((m) => (
          <div key={m.id} className="appt">
            <div className="info">
              <b>{m.medicine} <small>({m.quantity})</small>{m.fulfilment && <> <Pill kind={m.fulfilment === "dispensed" ? "ok" : "warn"}>{DISPENSED[m.fulfilment] ?? m.fulfilment}</Pill></>}</b>
              <small>{m.pharmacy ? `Sent to ${m.pharmacy}.` : "Not sent to a pharmacy yet."}</small>
            </div>
          </div>
        ))}
      </Card>
      {(plans ?? []).map((p) => (
        <Card key={p.id} title={`Care plan: ${p.title}`} sub="As your clinic wrote it.">
          <ul>{p.goals.map((g, i) => <li key={i}>{g}</li>)}</ul>
          {p.tasks.filter((t) => t.status !== "cancelled").map((t) => (
            <div key={t.id} className="appt">
              <div className="info">
                <b>{t.title} <Pill kind={t.status === "done" ? "ok" : t.overdue ? "bad" : "warn"}>{t.status === "done" ? "done" : t.overdue ? "overdue" : "to do"}</Pill></b>
                <small>{t.owner_kind === "patient" ? "Yours" : `${t.owner_name || "The clinic"} will do this`}{t.due_on ? ` · by ${t.due_on}` : ""}</small>
              </div>
              {t.owner_kind === "patient" && t.status === "open" && <button className="btn ghost" onClick={() => void done(t.id)}>I have done this</button>}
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
    <Card title="Emergency access to your record" sub="A doctor without a care link opened your record because they had to act now. Your clinic reviews every time this happens.">
      {rows.map((r, i) => (
        <p key={i}><b>{r.doctor}</b>, {new Date(r.started_at).toLocaleString()}: {r.reason}. {r.reviewed ? <Pill kind="ok">reviewed by the clinic</Pill> : <Pill kind="warn">waiting for the clinic's review</Pill>}</p>
      ))}
    </Card>
  );
}
