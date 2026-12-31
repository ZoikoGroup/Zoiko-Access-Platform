import { useEffect, useState } from "react";
import { CareCards } from "./CareCards";
import { downloadMyData, getMyConditions, getMyHealth, getMyValues, type MyCondition, type MyHealth, type MyValue } from "../api";
import { Card, Pill, StatCard } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const KIND: Record<string, MessageKey> = {
  consultation_note: "rec.kindNote", result: "rec.kindResult", letter: "rec.kindLetter", imaging: "rec.kindImaging", other: "rec.kindOther",
};
const REQUEST: Record<string, MessageKey> = {
  lab_order: "rec.reqLab", pharmacy_request: "rec.reqPharmacy", homecare_referral: "rec.reqHomecare",
};

function Values({ id }: { id: string }) {
  const [values, setValues] = useState<MyValue[] | null>(null);
  const [error, setError] = useState("");
  async function load() {
    setError("");
    try { const got = await getMyValues(id); setValues(got.values); }
    catch (e) { setError(e instanceof Error ? e.message : t("rec.couldNotLoadValues")); }
  }
  if (values === null) {
    return (
      <div>
        <button className="btn ghost" onClick={() => void load()}>{t("rec.showValues")}</button>
        {error && <div className="error" role="alert">{error}</div>}
      </div>
    );
  }
  if (values.length === 0) return <small>{t("rec.noValues")}</small>;
  return (
    <>
    <div className="table-wrap" tabIndex={0} role="region" aria-label={t("rec.measuredValues")}>
      <table>
        <thead><tr><th>{t("rec.colWhat")}</th><th>{t("rec.colValue")}</th><th>{t("rec.colRange")}</th><th></th></tr></thead>
        <tbody>
          {values.map((v, i) => (
            <tr key={`${v.name}-${i}`}>
              <td>{v.name}</td>
              <td>{String(v.value)} {v.unit ?? ""}</td>
              <td>{v.low != null || v.high != null ? t("rec.range", { low: v.low ?? "…", high: v.high ?? "…" }) : "-"}</td>
              <td>{v.flag && v.flag !== "normal" ? <Pill kind="warn">{v.flag}</Pill> : null}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
    </>
  );
}

/** Everything the system holds about the patient's health, in one place, and a download of it. */
export function Records({ goTo }: { goTo: (page: "notes" | "requests") => void }) {
  const [data, setData] = useState<MyHealth | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [conditions, setConditions] = useState<MyCondition[] | null>(null);
  useEffect(() => { getMyConditions().then(setConditions).catch(() => setConditions([])); }, []);
  useEffect(() => {
    getMyHealth().then(setData).catch((e: unknown) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
  }, []);
  async function download() {
    setBusy(true); setError("");
    try { await downloadMyData(); }
    catch (e) { setError(e instanceof Error ? e.message : t("rec.couldNotPrepare")); }
    finally { setBusy(false); }
  }
  const refs = data && Array.isArray(data.references) ? data.references : null;
  return (
    <>
      <div className="hero">
        <div>
          <h1>{t("rec.title")}</h1>
          <p>{t("rec.intro")}</p>
        </div>
        <span className="spacer" />
        <button className="btn" disabled={busy} onClick={() => void download()}>{busy ? t("rec.preparing") : t("rec.download")}</button>
      </div>
      {error && <div className="error" role="alert">{error}</div>}
      {data === null ? <div className="notice">{error ? t("rec.couldNotLoadRecords") : t("common.loading")}</div> : (
        <>
          <div className="grid stats">
            <StatCard icon="services" label={t("rec.statNotes")} value={data.counts.notes} note={t("rec.statNotesNote")} />
            <StatCard icon="reports" label={t("rec.statResults")} value={data.counts.results} note={t("rec.statResultsNote", { n: data.counts.values_ready })} />
            <StatCard icon="shield" label={t("rec.heldTitle")} value={data.counts.references} note={t("rec.statHeldNote")} />
          </div>
          <div className="grid"><CareCards /></div>
          <div className="grid">
            <Card title={t("rec.results", { n: data.results.length })} sub={t("rec.resultsSub")}
              action={<button className="btn ghost" onClick={() => goTo("requests")}>{t("rec.allRequests")}</button>}>
              {data.results.length === 0 ? <div className="empty">{t("rec.noResults")}</div> : data.results.map((r) => (
                <div key={r.id} className="appt">
                  <div className="info">
                    <b>{r.label} <Pill kind={r.state === "reviewed" ? "ok" : "warn"}>{r.state === "reviewed" ? t("rec.reviewed") : t("rec.waitingDoctor")}</Pill></b>
                    <small>{REQUEST[r.kind] ? t(REQUEST[r.kind]) : r.kind} · {r.partner}{r.result_at ? ` · ${t("rec.resultOn", { date: new Date(r.result_at).toLocaleDateString() })}` : ""}</small>
                    {r.values_ready ? <Values id={r.id} /> : <small>{r.result_at && r.has_values === false ? t("rec.reportOnly") : r.state === "reviewed" ? t("rec.valuesAfterReview") : t("rec.valuesWhenReviewed")}</small>}
                  </div>
                </div>
              ))}
            </Card>
            <Card title={t("rec.notes", { n: data.notes.length })} action={<button className="btn ghost" onClick={() => goTo("notes")}>{t("rec.readNotes")}</button>}>
              {!data.notes_enabled ? <div className="empty">{t("rec.notesOff")}</div>
                : data.notes.length === 0 ? <div className="empty">{t("rec.noNotes")}</div>
                : data.notes.map((n) => (
                  <div key={n.id} className="appt"><div className="info">
                    <b>{t("rec.visitOn", { date: n.note_date })} {n.corrected && <Pill kind="info">{t("rec.corrected")}</Pill>}</b>
                    <small>{n.author_name || t("rec.yourDoctor")}{n.for_name ? ` · ${t("rec.about", { name: n.for_name })}` : ""}</small>
                  </div></div>
                ))}
            </Card>
            <Card title={t("rec.condTitle")} sub={t("rec.condSub")}>
              {conditions === null ? <div className="empty">{t("common.loading")}</div>
                : conditions.length === 0 ? <div className="empty">{t("rec.condNone")}</div>
                : conditions.map((c) => (
                  <div key={c.id} className="appt"><div className="info">
                    <b>{c.label}</b>
                    <small>{t("rec.condSince", { date: c.set_at.slice(0, 10) })}</small>
                  </div></div>
                ))}
            </Card>
            <Card title={t("rec.heldTitle")} sub={t("rec.heldSub")}>
              {refs === null ? <div className="empty">{t("rec.heldOff")}</div>
                : refs.length === 0 ? <div className="empty">{t("rec.heldNone")}</div>
                : refs.map((r) => (
                  <div key={r.id} className="appt">
                    <div className="info">
                      <b>{KIND[r.kind] ? t(KIND[r.kind]) : r.kind} <small>{t("rec.dated", { date: r.refers_to })}</small></b>
                      <small>{t("rec.heldBy", { org: r.organization.name || t("rec.yourClinic"), system: r.system })}</small>
                    </div>
                    {r.status === "withdrawn" ? <Pill kind="warn">{t("rec.noLongerHeld")}</Pill> : <Pill kind="ok">{t("rec.held")}</Pill>}
                  </div>
                ))}
            </Card>
          </div>
        </>
      )}
    </>
  );
}
