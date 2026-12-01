import { useEffect, useState } from "react";
import { answerMyRequest, disputeMyResult, getMyPrescription, getMyRequestsPage, getMyTrend, getMyValues, getNomination, getPharmacies, nominatePharmacy, type DisputeReason, type MyPrescription, type MyRequest, type MyValue, type Nomination, type Pharmacy, type TrendPoint } from "../api";
import { Card, Pill, type PillKind } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

/** A small line of the numeric points, with the normal range shaded when the lab gave one. */
function Sparkline({ points }: { points: TrendPoint[] }) {
  const nums = points.filter((p) => typeof p.value === "number") as (TrendPoint & { value: number })[];
  if (nums.length < 2) return null;
  const w = 240, h = 60, pad = 4;
  const low = nums[nums.length - 1].low, high = nums[nums.length - 1].high;
  const all = [...nums.map((p) => p.value), ...(low != null ? [low] : []), ...(high != null ? [high] : [])];
  const min = Math.min(...all), max = Math.max(...all), span = max - min || 1;
  const x = (i: number) => pad + (i * (w - 2 * pad)) / (nums.length - 1);
  const y = (v: number) => h - pad - ((v - min) * (h - 2 * pad)) / span;
  return (
    <svg width={w} height={h} role="img" aria-label={t("req.trendLine")} style={{ display: "block", margin: "4px 0" }}>
      {low != null && high != null && <rect x={pad} width={w - 2 * pad} y={y(high)} height={Math.max(1, y(low) - y(high))} fill="currentColor" opacity={0.08} />}
      <polyline fill="none" stroke="currentColor" strokeWidth={2} points={nums.map((p, i) => `${x(i)},${y(p.value)}`).join(" ")} />
      {nums.map((p, i) => <circle key={p.request} cx={x(i)} cy={y(p.value)} r={3} fill="currentColor" />)}
    </svg>
  );
}

const KIND: Record<MyRequest["kind"], MessageKey> = {
  lab_order: "req.kindLab", pharmacy_request: "req.kindPharmacy", homecare_referral: "req.kindHomecare",
};

// What the pharmacy supplied (DEV-405), in plain words.
const DISPENSED: Record<string, MessageKey> = {
  dispensed: "req.dispensed",
  partial: "req.partial",
  not_dispensed: "req.notDispensed",
};
const SUPPLY: Record<string, MessageKey> = { supplied: "req.supplied", part_supplied: "req.partSupplied", not_supplied: "req.notSupplied" };
const WHY: Record<string, MessageKey> = {
  out_of_stock: "req.whyStock", not_suitable: "req.whyNotSuitable", not_collected: "req.whyNotCollected",
  no_legal_prescription: "req.whyNoLegal", patient_declined: "req.whyDeclined", other: "req.whyOther",
};

// Plain words for where each request stands. A ready result is never described as read by a doctor.
function words(r: MyRequest): { text: string; kind: PillKind; hint: string } {
  if (r.prescription && !r.partner && r.state === "requested") {
    return { text: t("req.choosePharmacy"), kind: "warn", hint: t("req.choosePharmacyHint") };
  }
  if (r.prescription && (r.state === "result_available" || r.state === "reviewed")) {
    const said = DISPENSED[r.dispense ?? ""];
    return { text: r.dispense === "dispensed" ? t("req.supplied") : t("req.pharmacyReplied"), kind: r.dispense === "dispensed" ? "ok" : "warn", hint: said ? t(said) : t("req.pharmacyRepliedHint") };
  }
  switch (r.state) {
    case "requested": return { text: t("req.sent"), kind: "info", hint: t("req.sentHint", { partner: r.partner }) };
    case "accepted": return { text: t("req.accepted"), kind: "info", hint: t("req.acceptedHint", { partner: r.partner }) };
    case "in_progress": return { text: t("req.inProgress"), kind: "info", hint: t("req.inProgressHint", { partner: r.partner }) };
    case "declined": return { text: t("req.notPossible"), kind: "bad", hint: t("req.notPossibleHint", { partner: r.partner }) };
    case "result_available": return { text: t("req.resultReady"), kind: "warn", hint: t("req.resultReadyHint") };
    case "reviewed": return { text: t("req.reviewed"), kind: "ok", hint: t("req.reviewedHint") };
    case "cancelled": return { text: t("req.cancelled"), kind: "info", hint: t("req.cancelledHint") };
  }
}

const OPEN = ["requested", "accepted", "in_progress"];

// Why a result is held from you (DEV-385), in plain words.
const HELD: Record<string, MessageKey> = {
  identity_check: "req.heldIdentity",
  dispute: "req.heldDispute",
  not_theirs: "req.heldNotTheirs",
};
const REASONS: { code: DisputeReason; text: MessageKey }[] = [
  { code: "not_me", text: "req.notMine" },
  { code: "wrong_test", text: "req.wrongTest" },
  { code: "wrong_values", text: "req.wrongValues" },
];

/** "Something wrong with this result?": a reason from a list (no free text), sent to the clinic. */
function Dispute({ id, onDone }: { id: string; onDone: () => void }) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState<DisputeReason>("not_me");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!open) return <span><button className="btn ghost" onClick={() => setOpen(true)}>{t("req.somethingWrong")}</button></span>;
  return (
    <span style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
      <select aria-label={t("req.whatIsWrong")} value={reason} onChange={(e) => setReason(e.target.value as DisputeReason)}>
        {REASONS.map((x) => <option key={x.code} value={x.code}>{t(x.text)}</option>)}
      </select>
      <button className="btn" disabled={busy} onClick={() => {
        setBusy(true); setError("");
        disputeMyResult(id, reason).then(() => { setOpen(false); onDone(); })
          .catch((e: Error) => setError(e.message)).finally(() => setBusy(false));
      }}>{t("req.tellClinic")}</button>
      <button className="btn ghost" onClick={() => setOpen(false)}>{t("appts.cancel")}</button>
      {error && <small role="alert" style={{ color: "var(--bad)" }}>{error}</small>}
    </span>
  );
}

/** The pharmacy your prescriptions go to (DEV-405). You can change it at any time; a prescription
 *  you have already agreed to stays with the pharmacy it went to. */
function MyPharmacy({ person, pharmacies, nomination, onSaved }: {
  person: string; pharmacies: Pharmacy[]; nomination: Nomination | null; onSaved: (n: Nomination) => void;
}) {
  const [choice, setChoice] = useState(nomination?.pharmacy ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  return (
    <Card title={t("req.myPharmacy")}>
      <p style={{ marginTop: 0 }}>
        {nomination ? <>{t("req.goTo")} <b>{nomination.name}</b>.</> : t("req.notChosen")}
        {" "}{t("req.onlyLearns")}
      </p>
      {pharmacies.length === 0 ? <div className="empty">{t("req.noPharmacy")}</div> : (
        <span style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <select aria-label={t("req.kindPharmacy")} value={choice} onChange={(e) => { setChoice(e.target.value); setSaved(false); }}>
            <option value="">{t("req.choosePharmacyDots")}</option>
            {pharmacies.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
          <button className="btn" disabled={busy || !choice || choice === nomination?.pharmacy} onClick={() => {
            setBusy(true); setError("");
            nominatePharmacy(person, choice).then((n) => { onSaved(n); setSaved(true); })
              .catch((e: Error) => setError(e.message)).finally(() => setBusy(false));
          }}>{t("profile.save")}</button>
          {saved && <small role="status">{t("common.saved")}</small>}
          {error && <small role="alert" style={{ color: "var(--bad)" }}>{error}</small>}
        </span>
      )}
    </Card>
  );
}

/** Your prescription and, once the pharmacy has replied, what it supplied for each item. */
function PrescriptionView({ rx }: { rx: MyPrescription }) {
  return (
    <div role="region" aria-label={t("req.prescription")}>
      <table style={{ width: "100%", fontSize: 13 }}>
        <thead><tr><th align="left">{t("req.medicine")}</th><th align="left">{t("req.howToTake")}</th><th align="right">{t("req.amount")}</th>{rx.outcome && <th align="left">{t("req.kindPharmacy")}</th>}</tr></thead>
        <tbody>
          {rx.items.map((it, i) => {
            const d = rx.dispense.find((x) => x.item === i);
            return (
              <tr key={i}>
                <td><b>{it.name}</b><br /><small>{it.dose}</small></td>
                <td>{it.directions}{it.days ? <><br /><small>{t("req.forDays", { n: it.days })}</small></> : null}</td>
                <td align="right">{it.quantity} {it.unit}</td>
                {rx.outcome && <td>{d ? <>{SUPPLY[d.status] ? t(SUPPLY[d.status]) : d.status}{d.status === "part_supplied" ? ` (${d.quantity})` : ""}{d.reason ? <><br /><small>{WHY[d.reason] ? t(WHY[d.reason]) : d.reason}</small></> : null}{d.supplied_name ? <><br /><small>{t("req.givenAs", { name: d.supplied_name })}</small></> : null}</> : ""}</td>}
              </tr>
            );
          })}
        </tbody>
      </table>
      <small style={{ display: "block", marginTop: 6 }}>{t("req.copyNote")}</small>
    </div>
  );
}

export function MyRequests({ person }: { person?: string }) {
  const [rows, setRows] = useState<MyRequest[] | null>(null);
  const [pharmacies, setPharmacies] = useState<Pharmacy[]>([]);
  const [nomination, setNomination] = useState<Nomination | null>(null);
  const [pick, setPick] = useState<Record<string, string>>({});
  const [rx, setRx] = useState<Record<string, MyPrescription>>({});
  useEffect(() => {
    getPharmacies().then(setPharmacies).catch(() => setPharmacies([]));
    if (person) getNomination(person).then(setNomination).catch(() => setNomination(null));
  }, [person]);
  async function showPrescription(id: string) {
    setBusy(id); setError("");
    try { const got = await getMyPrescription(id); setRx({ ...rx, [id]: got }); }
    catch (e) { setError(e instanceof Error ? e.message : t("req.couldNotLoadRx")); }
    finally { setBusy(""); }
  }
  const [error, setError] = useState("");
  const [busy, setBusy] = useState("");
  const [values, setValues] = useState<Record<string, MyValue[]>>({});
  const [trend, setTrend] = useState<{ requestId: string; name: string; points: TrendPoint[] } | null>(null);
  const [trendBusy, setTrendBusy] = useState(false);
  async function showValues(id: string) {
    setBusy(id); setError("");
    try { const got = await getMyValues(id); setValues({ ...values, [id]: got.values }); }
    catch (e) { setError(e instanceof Error ? e.message : t("req.couldNotLoadValues")); }
    finally { setBusy(""); }
  }
  async function openTrend(requestId: string, v: MyValue) {
    const key = v.code || v.name;
    setTrendBusy(true); setError("");
    try {
      const points = await getMyTrend(requestId, key);
      setTrend({ requestId, name: v.name, points });
    } catch (e) {
      setError(e instanceof Error ? e.message : t("req.couldNotLoadTrend"));
    } finally {
      setTrendBusy(false);
    }
  }
  const [more, setMore] = useState<string | null>(null);
  const load = () => getMyRequestsPage().then((p) => { setRows(p.requests); setMore(p.next_cursor ?? null); })
    .catch((e: unknown) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
  async function older() {
    if (!more) return;
    try { const p = await getMyRequestsPage(more); setRows([...(rows ?? []), ...p.requests]); setMore(p.next_cursor ?? null); }
    catch (e) { setError(e instanceof Error ? e.message : t("req.couldNotLoadOlder")); }
  }
  useEffect(() => { void load(); }, []);
  async function answer(id: string, step: "agree" | "decline" | "withdraw") {
    setBusy(id); setError("");
    try { await answerMyRequest(id, step, step === "agree" ? pick[id] || undefined : undefined); await load(); }
    catch (e) {
      const err = e as { code?: string; fields?: string[] };
      const code = err.code;
      setError(code === "VALIDATION_FAILED" && err.fields?.includes("pharmacy") ? t("req.chooseFirst")
        : code === "VALIDATION_FAILED" ? t("req.addName")
        : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(""); }
  }
  return (
    <>
      <div className="hero"><div>
        <h1>{t("req.title")}</h1>
        <p>{t("req.lead")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <div className="grid">
        {person && <MyPharmacy key={nomination?.pharmacy ?? ""} person={person} pharmacies={pharmacies} nomination={nomination} onSaved={setNomination} />}
        <Card title={t("req.requests", { n: rows?.length ?? 0 })}>
          {rows === null ? <div className="empty">{t("common.loading")}</div> : rows.length === 0
            ? <div className="empty">{t("req.none")}</div>
            : rows.map((r) => {
              const w = words(r);
              return (
                <div className="appt" key={r.id}>
                  <div className="info">
                    <b>{r.label}</b>
                    <small>{t("req.meta", { kind: t(KIND[r.kind]), partner: r.partner || t("req.noPharmacyYet"), date: r.created_at.slice(0, 10) })}</small>
                    <small>{w.hint}</small>
                    {r.held && <small role="status"><Pill kind={r.held === "not_theirs" ? "info" : "warn"}>{t("req.onHold")}</Pill> {HELD[r.held] ? t(HELD[r.held]) : ""}</small>}
                    {r.dispute === "confirmed" && !r.held && <small>{t("req.confirmedYours")}</small>}
                    {r.consent === "pending" && OPEN.includes(r.state) && (
                      <small>
                        <b>{t("req.agreementNeeded")}</b> {t("req.agreementText", { partner: r.partner })}
                      </small>
                    )}
                    {r.consent === "granted" && r.consent_expires_at && (
                      <small>{t("req.agreedUntil", { date: r.consent_expires_at.slice(0, 10) })}</small>
                    )}
                    {r.consent === "expired" && OPEN.includes(r.state) && <small>{t("req.agreementEnded")}</small>}
                    {r.consent === "declined" && <small>{t("req.saidNo")}</small>}
                    {r.consent === "withdrawn" && <small>{t("req.tookBack")}</small>}
                    {r.prescription && r.consent === "pending" && r.state === "requested" && pharmacies.length > 0 && (
                      <span style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
                        <label htmlFor={`rx-${r.id}`}><small>{r.partner ? t("req.sendDifferent") : t("req.sendTo")}</small></label>
                        <select id={`rx-${r.id}`} value={pick[r.id] ?? ""} onChange={(e) => setPick({ ...pick, [r.id]: e.target.value })}>
                          <option value="">{r.partner ? t("req.asNow", { name: r.partner }) : nomination ? t("req.myPharmacyName", { name: nomination.name }) : t("req.choosePharmacyDots")}</option>
                          {pharmacies.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                        </select>
                      </span>
                    )}
                    {(r.consent === "pending" || r.consent === "expired") && OPEN.includes(r.state) && (
                      <span style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                        <button className="btn" disabled={busy === r.id} onClick={() => void answer(r.id, "agree")}>{t("req.agree")}</button>
                        {r.consent === "pending" && <button className="btn ghost" disabled={busy === r.id} onClick={() => void answer(r.id, "decline")}>{t("req.decline")}</button>}
                      </span>
                    )}
                    {r.consent === "granted" && (
                      <span><button className="btn ghost" disabled={busy === r.id} onClick={() => void answer(r.id, "withdraw")}>{t("req.withdraw")}</button></span>
                    )}
                    {r.prescription && !rx[r.id] && (
                      <span><button className="btn ghost" disabled={busy === r.id} onClick={() => void showPrescription(r.id)}>{t("req.seePrescription")}</button></span>
                    )}
                    {rx[r.id] && <PrescriptionView rx={rx[r.id]} />}
                    {r.result_at && !r.prescription && !r.held && r.dispute !== "not_theirs" && (
                      <Dispute id={r.id} onDone={() => void load()} />
                    )}
                    {r.values_ready && !values[r.id] && (
                      <span><button className="btn ghost" disabled={busy === r.id} onClick={() => void showValues(r.id)}>{t("req.seeValues")}</button></span>
                    )}
                    {values[r.id] && (
                      <div role="region" aria-label={t("req.valuesFor", { label: r.label })}>
                        <table style={{ width: "100%", fontSize: 13 }}>
                          <thead><tr><th align="left">{t("req.test")}</th><th align="right">{t("req.value")}</th><th align="left">{t("req.unit")}</th><th align="left">{t("req.usualRange")}</th><th align="right">{t("req.action")}</th></tr></thead>
                          <tbody>
                            {values[r.id].map((v, i) => (
                              <tr key={i}>
                                <td>{v.name}</td>
                                <td align="right"><b>{String(v.value)}</b>{v.flag && v.flag !== "normal" ? ` (${v.flag})` : ""}</td>
                                <td>{v.unit ?? ""}</td>
                                <td>{v.low != null || v.high != null ? t("req.range", { low: v.low ?? "", high: v.high ?? "" }) : ""}</td>
                                <td align="right">
                                  {typeof v.value === "number" && (
                                    <button
                                      className="btn ghost"
                                      style={{ padding: "0 6px", fontSize: 12 }}
                                      title={t("req.trendTitle")}
                                      disabled={trendBusy}
                                      onClick={() => void openTrend(r.id, v)}
                                    >
                                      {t("req.trend")}
                                    </button>
                                  )}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                        {trend && trend.requestId === r.id && (
                          <div role="region" aria-label={t("req.overTime", { name: trend.name })} style={{ marginTop: 10, padding: 10, border: "1px solid var(--line)", borderRadius: 8 }}>
                            <b>{t(trend.points.length === 1 ? "req.overTimeOne" : "req.overTimeMany", { name: trend.name, n: trend.points.length })}</b>
                            <Sparkline points={trend.points} />
                            <table style={{ width: "100%", fontSize: 12, marginTop: 4 }}>
                              <tbody>
                                {trend.points.map((p) => (
                                  <tr key={p.request}>
                                    <td>{p.at?.slice(0, 10)}</td>
                                    <td align="right"><b>{String(p.value)}</b> {p.unit}</td>
                                    <td><small>{p.label}</small></td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                            <div style={{ marginTop: 6 }}>
                              <button className="btn ghost" onClick={() => setTrend(null)}>{t("req.hideTrend")}</button>
                            </div>
                          </div>
                        )}
                        <small style={{ display: "block", marginTop: 6 }}>{t("req.valuesNote")}</small>
                      </div>
                    )}
                  </div>
                  {r.urgency === "urgent" && <Pill kind="warn">{t("req.urgent")}</Pill>}
                  <Pill kind={w.kind}>{w.text}</Pill>
                </div>
              );
            })}
          {more && <div style={{ marginTop: 8 }}><button className="btn ghost" onClick={() => void older()}>{t("req.showOlder")}</button></div>}
        </Card>
      </div>
    </>
  );
}
