import { useState } from "react";
import { t } from "@shared/i18n";
import { ApiError, getProviders, verifyProviderName, withdrawProviderCheck, type Staff } from "../api";
import type { ProviderRow } from "../types";
import { Gate, useLoad } from "../useLoad";
import { Card, Pill, Table } from "../ui";
import { NoStaff } from "./Appointments";
import { ProviderCredentials } from "./ProviderCredentials";

const next = (local: string | null, zone: string | null) =>
  local && zone ? `${local.replace("T", " ").slice(0, 16)} (${zone})` : t("ops.providers.noneBooked");

export function Providers({ staff }: { staff: Staff | null }) {
  const [version, setVersion] = useState(0);
  const result = useLoad(getProviders, 30_000, version);
  const [open, setOpen] = useState("");                  // the doctor whose check form is open
  const [mode, setMode] = useState<"verify" | "withdraw">("verify");
  const [basis, setBasis] = useState("licence_register");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [looking, setLooking] = useState<{ id: string; name: string } | null>(null);
  if (!staff) return <NoStaff />;

  async function run(work: () => Promise<unknown>, success: string) {
    setBusy(true); setError(""); setNote("");
    try { await work(); setNote(success); setOpen(""); setText(""); setVersion((v) => v + 1); }
    catch (e) { setError(problem(e)); }
    finally { setBusy(false); }
  }

  /** The plain reason a name check was refused, from the field the server named. */
  function problem(e: unknown): string {
    if (e instanceof ApiError && e.fields.length > 0) {
      if (e.fields.includes("name")) return t("ops.providers.err.name");
      if (e.fields.includes("note")) return t("ops.providers.err.note");
      if (e.fields.includes("basis")) return t("ops.providers.err.basis");
    }
    return e instanceof Error ? e.message : t("common.didNotWork");
  }

  function mark(p: ProviderRow) {
    const c = p.name_check;
    if (c.state === "verified") return <Pill kind="ok">{t("ops.providers.nameChecked")}</Pill>;
    if (c.state === "name_changed") return <Pill kind="warn">{t("ops.providers.nameChanged")}</Pill>;
    if (c.state === "withdrawn") return <Pill kind="bad">{t("ops.providers.checkWithdrawn")}</Pill>;
    return <Pill kind="info">{t("ops.providers.notChecked")}</Pill>;
  }

  return (
    <Gate result={result}>
      {(d) => (
        <>
          <div className="hero"><div>
            <h1>{t("ops.nav.providers")}</h1>
            <p>{t("ops.providers.leadStart", { org: staff.organizationName, days: d.days })}
              {d.can_manage ? t("ops.providers.leadManage") : t("ops.providers.leadReadOnly")}
</p>
          </div></div>
          {error && <div className="error" role="alert">{error}</div>}
          {note && <div className="success" role="status">{note}</div>}
          <div className="grid">
            <Card title={t(d.providers.length === 1 ? "ops.providers.doctorCountOne" : "ops.providers.doctorCountMany", { count: d.providers.length })}>
              <Table headers={[t("ops.services.colDoctor"), t("ops.providers.colNameCheck"), t("ops.providers.colConfirmedAppts"), t("ops.providers.colFreeTimes"), t("ops.providers.colNextAppt"), t("ops.providers.colCredentials")]}
                empty={t("ops.providers.empty")}
                rows={d.providers.map((p) => [
                  p.name || p.id,
                  <span key="c">{mark(p)}
                    {p.name_check.state === "verified" && <small style={{ display: "block" }}>{t("ops.providers.basisOn", { basis: p.name_check.basis_text ?? "", date: p.name_check.checked_on ?? "" })}{p.name_check.note ? `: ${p.name_check.note}` : ""}</small>}
                    {p.name_check.state === "withdrawn" && p.name_check.reason && <small style={{ display: "block" }}>{p.name_check.reason}</small>}
                    {d.can_manage && open !== p.id && (
                      <span style={{ display: "block" }}>
                        {p.name_check.state !== "verified" && (
                          <button className="btn ghost" onClick={() => { setOpen(p.id); setMode("verify"); setError(""); setNote(""); }}>{t("ops.providers.recordCheck")}</button>
                        )}
                        {p.name_check.state === "verified" && (
                          <button className="btn ghost" onClick={() => { setOpen(p.id); setMode("withdraw"); setError(""); setNote(""); }}>{t("ops.providers.withdrawCheck")}</button>
                        )}
                      </span>
                    )}
                    {d.can_manage && open === p.id && mode === "verify" && (
                      <span className="form-row" style={{ display: "block" }}>
                        <select aria-label={t("ops.providers.whatCheckedAria", { name: p.name || p.id })} value={basis} onChange={(e) => setBasis(e.target.value)}>
                          {Object.entries(d.bases).map(([code, label]) => <option key={code} value={code}>{label}</option>)}
                        </select>{" "}
                        <input aria-label={t("ops.providers.noteAria", { name: p.name || p.id })} placeholder={t("ops.providers.notePlaceholder")} maxLength={200}
                          value={text} onChange={(e) => setText(e.target.value)} />{" "}
                        <button className="btn" disabled={busy} onClick={() => void run(() => verifyProviderName(p.id, basis, text), t("ops.providers.checkRecorded"))}>{t("ops.providers.saveCheck")}</button>{" "}
                        <button className="btn ghost" onClick={() => setOpen("")}>{t("ops.services.cancel")}</button>
                      </span>
                    )}
                    {d.can_manage && open === p.id && mode === "withdraw" && (
                      <span className="form-row" style={{ display: "block" }}>
                        <input aria-label={t("ops.providers.reasonWithdrawAria", { name: p.name || p.id })} placeholder={t("ops.providers.reasonRequiredPlaceholder")} maxLength={200}
                          value={text} onChange={(e) => setText(e.target.value)} />{" "}
                        <button className="btn" disabled={busy || text.trim().length < 3} onClick={() => void run(() => withdrawProviderCheck(p.id, text), t("ops.providers.checkWithdrawnMsg"))}>{t("ops.services.withdraw")}</button>{" "}
                        <button className="btn ghost" onClick={() => setOpen("")}>{t("ops.services.cancel")}</button>
                      </span>
                    )}
                  </span>,
                  p.upcoming,
                  p.open_times === 0 ? <Pill key="f" kind="warn">{t("ops.providers.noneFree")}</Pill> : p.open_times,
                  next(p.next_local, p.next_zone),
                  <button key="q" className="btn ghost" onClick={() => setLooking({ id: p.id, name: p.name || p.id })}>
                    {t("ops.providers.qualifications")}<span className="sr-only"> {t("ops.providers.qualificationsOf", { name: p.name || p.id })}</span>
                  </button>,
                ])} />
            </Card>
            {looking && <ProviderCredentials key={looking.id} doctor={looking.id} name={looking.name} onClose={() => setLooking(null)} />}
          </div>
        </>
      )}
    </Gate>
  );
}
