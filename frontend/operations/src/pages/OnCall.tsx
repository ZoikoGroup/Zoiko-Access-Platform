import { useState } from "react";
import { formatWhen, t } from "@shared/i18n";
import { addOnCallShift, endOnCallShift, getOnCall, type ClinicRota } from "../api";
import { Card } from "../ui";
import { Gate, useLoad } from "../useLoad";

/** The clinic's on-call rota (GHE-16 TC45). */
export function OnCall() {
  const [version, setVersion] = useState(0);
  const result = useLoad(getOnCall, 60_000, version);
  return <Gate result={result}>{(d) => <Rota d={d} onChanged={() => setVersion((v) => v + 1)} />}</Gate>;
}

function Rota({ d, onChanged }: { d: ClinicRota; onChanged: () => void }) {
  const [owner, setOwner] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const person = owner || d.people[0]?.id || "";

  async function run(act: () => Promise<unknown>, done: string) {
    setBusy(true); setError(""); setNote("");
    try { await act(); setNote(done); setFrom(""); setTo(""); onChanged(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  const iso = (local: string) => (local ? new Date(local).toISOString() : "");

  return (
    <div className="grid">
      <Card title={t("ops.oncall.title")} sub={t("ops.oncall.sub")}>
        {d.stale && <div className="error" role="alert">{t("ops.oncall.gap")}</div>}
        {d.covered_until && <div className="success" role="status">{t("ops.oncall.covered", { at: formatWhen(d.covered_until) })}</div>}
        {!d.stale && !d.covered_now && d.shifts.length === 0 && <div className="empty">{t("ops.oncall.none")}</div>}
        {d.shifts.map((s) => (
          <div key={s.public_id} className="appt">
            <div className="info">
              <b style={{ overflowWrap: "anywhere" }}>{s.owner || t("ops.oncall.cannotAct")}</b>
              <small>{formatWhen(s.starts_at)} - {formatWhen(s.ends_at)}{!s.can_act && ` - ${t("ops.oncall.cannotAct")}`}</small>
            </div>
            {d.can_manage && (
              <button className="btn ghost" disabled={busy} onClick={() => void run(() => endOnCallShift(s.public_id), "")}>{t("ops.oncall.end")}</button>
            )}
          </div>
        ))}
        {d.can_manage && (
          <form className="profile-form" onSubmit={(e) => { e.preventDefault(); void run(() => addOnCallShift(person, iso(from), iso(to)), t("ops.oncall.added")); }}>
            <label>{t("ops.oncall.person")}<select value={person} onChange={(e) => setOwner(e.target.value)}>{d.people.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
            <label>{t("ops.oncall.from")}<input type="datetime-local" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
            <label>{t("ops.oncall.to")}<input type="datetime-local" required value={to} onChange={(e) => setTo(e.target.value)} /></label>
            {error && <div className="error" role="alert">{error}</div>}
            {note && <div className="success" role="status">{note}</div>}
            <div><button className="btn" type="submit" disabled={busy || !person || !to}>{t("ops.oncall.add")}</button></div>
          </form>
        )}
      </Card>
    </div>
  );
}
