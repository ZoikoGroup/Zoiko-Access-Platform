import { useEffect, useState } from "react";
import { getMyRequestsPage, getMyResult, type MyRequest, type MyResultDetail } from "../api";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";
import { Dispute, HELD, words } from "./MyRequests";

const day = (iso: string | null) => (iso ? new Date(iso).toLocaleDateString() : "");

/** One result and where it came from (URL architecture /portal/patient/results/{id}; DEV-441). */
function Detail({ id, onBack }: { id: string; onBack: () => void }) {
  const [r, setR] = useState<MyResultDetail | null>(null);
  const [error, setError] = useState("");
  const load = () => getMyResult(id).then(setR)
    .catch((e: unknown) => setError(e instanceof Error ? e.message : t("res.couldNotLoad")));
  useEffect(() => { void load(); }, [id]);
  if (error) return <Card title={t("res.title")}><div className="error" role="alert">{error}</div><button className="btn ghost" onClick={onBack}>{t("res.back")}</button></Card>;
  if (r === null) return <div className="notice">{t("common.loading")}</div>;
  const w = words(r);
  return (
    <>
      <div className="hero"><div>
        <h1>{r.label}</h1>
        <p><Pill kind={w.kind}>{w.text}</Pill> {w.hint}</p>
      </div><span className="spacer" /><button className="btn ghost" onClick={onBack}>{t("res.back")}</button></div>
      {r.held && <div className="notice" role="status">{HELD[r.held] ? t(HELD[r.held]) : t("req.onHold")}</div>}
      <div className="grid">
        <Card title={t("res.whereFrom")} sub={t("res.whereFromSub")}>
          <ol className="timeline">
            <li>{t("res.askedBy", { clinic: r.ordered_by, date: day(r.created_at) })}</li>
            <li>{t("res.doneBy", { source: r.source })}</li>
            {r.versions.map((v) => (
              <li key={v.version}>
                {v.version === 1 ? t("res.firstReceived", { date: day(v.received_at) })
                  : t("res.corrected", { n: v.version, date: day(v.received_at) })}
                {v.preliminary && <> <Pill kind="warn">{t("res.notFinal")}</Pill></>}
                {v.current && <> <Pill kind="info">{t("res.latest")}</Pill></>}
              </li>
            ))}
            {r.reviewed_at && <li>{t("res.reviewedBy", { who: r.reviewed_by || t("res.aDoctor"), date: day(r.reviewed_at) })}</li>}
            {r.followup_by && r.followup_since && <li>{t("res.followupBy", { who: r.followup_by, date: day(r.followup_since) })}</li>}
            {r.withdrawn && <li><Pill kind="bad">{t("res.withdrawn")}</Pill></li>}
          </ol>
        </Card>
        {r.doctor_message && (
          <Card title={t("res.doctorMessage")}>
            <p style={{ whiteSpace: "pre-wrap", margin: 0 }}>{r.doctor_message}</p>
          </Card>
        )}
        <Card title={t("rec.measuredValues")}>
          {r.values === null ? <div className="empty">{r.result_at && r.has_values === false ? t("rec.reportOnly") : r.state === "reviewed" ? t("rec.valuesAfterReview") : t("rec.valuesWhenReviewed")}</div>
            : r.values.length === 0 ? <div className="empty">{t("rec.noValues")}</div> : (
              <div className="table-wrap" tabIndex={0} role="region" aria-label={t("rec.measuredValues")}>
                <table>
                  <thead><tr><th>{t("rec.colWhat")}</th><th>{t("rec.colValue")}</th><th>{t("rec.colRange")}</th><th></th></tr></thead>
                  <tbody>{r.values.map((v, i) => (
                    <tr key={`${v.name}-${i}`}>
                      <td>{v.name}</td><td>{String(v.value)} {v.unit ?? ""}</td>
                      <td>{v.low != null || v.high != null ? t("rec.range", { low: v.low ?? "…", high: v.high ?? "…" }) : "-"}</td>
                      <td>{v.flag && v.flag !== "normal" ? <Pill kind="warn">{v.flag}</Pill> : null}</td>
                    </tr>
                  ))}</tbody>
                </table>
              </div>
            )}
          {r.result_at && !r.held && r.dispute !== "not_theirs" && <div style={{ marginTop: 12 }}><Dispute id={r.id} onDone={() => void load()} /></div>}
        </Card>
      </div>
    </>
  );
}

/** My tests and scans, newest first; one opens with where it came from. */
/** `openId` comes from the address (/portal/patient/results/<id>); `onOpen("")` goes back. */
export function Results({ openId = "", onOpen }: { openId?: string; onOpen?: (id: string) => void }) {
  const [rows, setRows] = useState<MyRequest[] | null>(null);
  const [more, setMore] = useState<string | null>(null);
  const [own, setOwn] = useState<string | null>(null);
  const open = onOpen ? openId || null : own;
  const setOpen = (id: string | null) => (onOpen ? onOpen(id ?? "") : setOwn(id));
  const [error, setError] = useState("");
  const tests = (list: MyRequest[]) => list.filter((r) => r.kind === "lab_order");
  useEffect(() => {
    getMyRequestsPage().then((p) => { setRows(tests(p.requests)); setMore(p.next_cursor ?? null); })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
  }, []);
  async function older() {
    if (!more) return;
    try { const p = await getMyRequestsPage(more); setRows([...(rows ?? []), ...tests(p.requests)]); setMore(p.next_cursor ?? null); }
    catch (e) { setError(e instanceof Error ? e.message : t("req.couldNotLoadOlder")); }
  }
  if (open) return <Detail id={open} onBack={() => setOpen(null)} />;
  return (
    <>
      <div className="hero"><div>
        <h1>{t("res.title")}</h1>
        <p>{t("res.lead")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        <Card title={t("res.list", { n: rows?.length ?? 0 })}>
          {rows === null ? <div className="empty">{t("common.loading")}</div>
            : rows.length === 0 ? <div className="empty">{t("res.none")}</div> : rows.map((r) => {
              const w = words(r);
              return (
                <div key={r.id} className="appt">
                  <div className="info">
                    <b>{r.label} <Pill kind={w.kind}>{w.text}</Pill></b>
                    <small>{r.partner} · {t("res.askedOn", { date: day(r.created_at) })}{r.result_at ? ` · ${t("rec.resultOn", { date: day(r.result_at) })}` : ""}</small>
                  </div>
                  <button className="btn ghost" onClick={() => setOpen(r.id)}>{t("res.open")}<span className="sr-only"> {r.label}</span></button>
                </div>
              );
            })}
          {more && <button className="btn ghost" onClick={() => void older()}>{t("res.older")}</button>}
        </Card>
      </div>
    </>
  );
}
