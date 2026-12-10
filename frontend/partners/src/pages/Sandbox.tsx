import { useEffect, useState } from "react";
import {
  checkSandboxMessage,
  createSandboxOrder,
  getSandbox,
  getSandboxOrders,
  simulateSandboxCancel,
  simulateSandboxReview,
  type SandboxCheck,
  type SandboxOrder,
  type SandboxPatient,
} from "../api";
import { Card, Pill, type PillKind } from "../ui";
import { t, formatWhen } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const SCENARIO: Record<string, MessageKey> = {
  normal: "part.sb.normal",
  abnormal: "part.sb.abnormal",
  critical: "part.sb.critical",
  corrected: "part.sb.corrected",
  held: "part.sb.held",
};
const scenario = (s: string) => (SCENARIO[s] ? t(SCENARIO[s]) : s);

const ORDER_STATE_KIND: Record<string, PillKind> = {
  requested: "warn",
  accepted: "info",
  in_progress: "info",
  result_available: "ok",
  reviewed: "ok",
  cancelled: "bad",
  declined: "bad",
};

/** A developer's sandbox (DEV-329, DEV-404): synthetic patients, message checker, and Pretend Clinic UK end-to-end orders. */
export function Sandbox() {
  const [patients, setPatients] = useState<SandboxPatient[] | null>(null);
  const [orders, setOrders] = useState<SandboxOrder[] | null>(null);
  const [open, setOpen] = useState<string>("");
  const [text, setText] = useState("");
  const [check, setCheck] = useState<SandboxCheck | null>(null);
  const [error, setError] = useState("");
  const [orderNotice, setOrderNotice] = useState("");

  // Create order form state
  const [selectedPatient, setSelectedPatient] = useState("synthetic-001");
  const [selectedKind, setSelectedKind] = useState("lab_order");
  const [selectedTest, setSelectedTest] = useState("26604007");
  const [selectedUrgency, setSelectedUrgency] = useState("routine");
  const [creating, setCreating] = useState(false);
  const [actionPending, setActionPending] = useState<string | null>(null);

  useEffect(() => {
    getSandbox()
      .then(setPatients)
      .catch((e: unknown) => setError(e instanceof Error ? e.message : t("part.sb.couldNotLoadPatients")));
    loadOrders();
  }, []);

  function loadOrders() {
    getSandboxOrders()
      .then(setOrders)
      .catch((e: unknown) => setError(e instanceof Error ? e.message : t("part.sb.couldNotLoadOrders")));
  }

  async function run() {
    setError("");
    setCheck(null);
    try {
      setCheck(await checkSandboxMessage(text));
    } catch (e) {
      setError(
        (e as { code?: string }).code === "VALIDATION_FAILED"
          ? t("part.sb.tooLarge")
          : e instanceof Error
          ? e.message
          : t("common.didNotWork")
      );
    }
  }

  async function handleCreateOrder(e: React.FormEvent) {
    e.preventDefault();
    setCreating(true);
    setError("");
    setOrderNotice("");
    try {
      const res = await createSandboxOrder({
        patient: selectedPatient,
        kind: selectedKind,
        test_code: selectedTest,
        urgency: selectedUrgency,
      });
      setOrderNotice(t("part.sb.dispatched", { no: res.order.ref_no }));
      loadOrders();
    } catch (err) {
      setError(err instanceof Error ? err.message : t("part.sb.failedCreate"));
    } finally {
      setCreating(false);
    }
  }

  async function handleSimulateReview(orderId: string) {
    setActionPending(orderId);
    setError("");
    try {
      await simulateSandboxReview(orderId);
      loadOrders();
    } catch (err) {
      setError(err instanceof Error ? err.message : t("part.sb.failedReview"));
    } finally {
      setActionPending(null);
    }
  }

  async function handleSimulateCancel(orderId: string) {
    setActionPending(orderId);
    setError("");
    try {
      await simulateSandboxCancel(orderId);
      loadOrders();
    } catch (err) {
      setError(err instanceof Error ? err.message : t("part.sb.failedCancel"));
    } finally {
      setActionPending(null);
    }
  }

  return (
    <>
      <Card title={t("part.sb.ordersTitle")}>
        <p>
          {t("part.sb.simulateBefore")} <b>{t("part.sb.pretendClinic")}</b> {t("part.sb.simulateAfter")}
        </p>
        {orderNotice && <div style={{ color: "green", marginBottom: 12 }}>{orderNotice}</div>}
        {error && <div className="error" role="alert" style={{ marginBottom: 12 }}>{error}</div>}

        <form onSubmit={handleCreateOrder} style={{ display: "flex", flexWrap: "wrap", gap: 12, alignItems: "flex-end", marginBottom: 20 }}>
          <div>
            <label htmlFor="sandbox-patient" style={{ display: "block", fontSize: 13, fontWeight: "bold", marginBottom: 4 }}>{t("part.sb.patient")}</label>
            <select
              id="sandbox-patient"
              className="field"
              value={selectedPatient}
              onChange={(e) => setSelectedPatient(e.target.value)}
              style={{ padding: "6px 10px" }}
            >
              {(patients ?? []).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} ({scenario(p.scenario)})
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="sandbox-kind" style={{ display: "block", fontSize: 13, fontWeight: "bold", marginBottom: 4 }}>{t("part.sb.kind")}</label>
            <select
              id="sandbox-kind"
              className="field"
              value={selectedKind}
              onChange={(e) => setSelectedKind(e.target.value)}
              style={{ padding: "6px 10px" }}
            >
              <option value="lab_order">{t("part.sb.lab")}</option>
              <option value="pharmacy_request">{t("part.sb.pharmacy")}</option>
              <option value="homecare_referral">{t("part.sb.homecare")}</option>
            </select>
          </div>

          <div>
            <label htmlFor="sandbox-test" style={{ display: "block", fontSize: 13, fontWeight: "bold", marginBottom: 4 }}>{t("part.sb.test")}</label>
            <select
              id="sandbox-test"
              className="field"
              value={selectedTest}
              onChange={(e) => setSelectedTest(e.target.value)}
              style={{ padding: "6px 10px" }}
            >
              <option value="26604007">{t("part.sb.fbc")}</option>
              <option value="27171005">{t("part.sb.urinalysis")}</option>
            </select>
          </div>

          <div>
            <label htmlFor="sandbox-urgency" style={{ display: "block", fontSize: 13, fontWeight: "bold", marginBottom: 4 }}>{t("clin.rx.urgency")}</label>
            <select
              id="sandbox-urgency"
              className="field"
              value={selectedUrgency}
              onChange={(e) => setSelectedUrgency(e.target.value)}
              style={{ padding: "6px 10px" }}
            >
              <option value="routine">{t("clin.rx.routine")}</option>
              <option value="urgent">{t("req.urgent")}</option>
            </select>
          </div>

          <button className="btn" type="submit" disabled={creating}>
            {creating ? t("part.sb.dispatching") : t("part.sb.dispatch")}
          </button>
        </form>

        <h4>{t("part.sb.ordersHeading")}</h4>
        {!orders || orders.length === 0 ? (
          <p style={{ color: "#666" }}>{t("part.sb.noOrders")}</p>
        ) : (
          <div style={{ overflowX: "auto" }}>
            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
              <thead>
                <tr style={{ borderBottom: "2px solid #ddd", textAlign: "start" }}>
                  <th style={{ padding: "8px 6px" }}>{t("part.sb.refNo")}</th>
                  <th style={{ padding: "8px 6px" }}>{t("clin.colPatient")}</th>
                  <th style={{ padding: "8px 6px" }}>{t("part.sb.testItem")}</th>
                  <th style={{ padding: "8px 6px" }}>{t("clin.rx.urgency")}</th>
                  <th style={{ padding: "8px 6px" }}>{t("clin.ref.colStatus")}</th>
                  <th style={{ padding: "8px 6px" }}>{t("part.sb.created")}</th>
                  <th style={{ padding: "8px 6px" }}>{t("part.sb.actions")}</th>
                </tr>
              </thead>
              <tbody>
                {orders.map((o) => (
                  <tr key={o.id} style={{ borderBottom: "1px solid #eee" }}>
                    <td style={{ padding: "8px 6px", fontFamily: "monospace" }}><b>{o.ref_no}</b></td>
                    <td style={{ padding: "8px 6px" }}>
                      {o.identity?.name ?? o.token}
                      <br />
                      <small style={{ color: "#777" }}>{t("part.sb.born", { date: o.identity?.birth_date ?? t("part.sb.unknown") })}</small>
                    </td>
                    <td style={{ padding: "8px 6px" }}>{o.label}</td>
                    <td style={{ padding: "8px 6px" }}>
                      <Pill kind={o.urgency === "urgent" ? "warn" : "info"}>{o.urgency}</Pill>
                    </td>
                    <td style={{ padding: "8px 6px" }}>
                      <Pill kind={ORDER_STATE_KIND[o.state] ?? "info"}>{o.state.replace("_", " ")}</Pill>
                    </td>
                    <td style={{ padding: "8px 6px", color: "#666" }}>
                      {formatWhen(o.created_at)}
                    </td>
                    <td style={{ padding: "8px 6px" }}>
                      {o.state === "result_available" && (
                        <button
                          className="btn small"
                          disabled={actionPending === o.id}
                          onClick={() => handleSimulateReview(o.id)}
                          style={{ marginInlineEnd: 6 }}
                        >
                          {actionPending === o.id ? t("part.sb.reviewing") : t("part.sb.simReview")}
                        </button>
                      )}
                      {(o.state === "requested" || o.state === "accepted" || o.state === "in_progress") && (
                        <button
                          className="btn ghost small"
                          disabled={actionPending === o.id}
                          onClick={() => handleSimulateCancel(o.id)}
                          style={{ marginInlineEnd: 6 }}
                        >
                          {actionPending === o.id ? t("part.sb.cancelling") : t("part.sb.simCancel")}
                        </button>
                      )}
                      {o.state === "reviewed" && <span style={{ color: "green", fontSize: 12 }}>✓ {t("clin.res.reviewed")}</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title={t("part.sb.patientsTitle")}>
        <p>
          {t("part.sb.patientsText")}
        </p>
        {(patients ?? []).map((p) => (
          <div key={p.id} className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
            <div className="info">
              <b>{p.name} <Pill kind={p.expect === "held" ? "warn" : "ok"}>{p.expect === "held" ? t("part.sb.wouldHold") : t("part.sb.wouldAccept")}</Pill></b>
              <small>{p.id} · {t("part.req.born", { date: p.birth_date })} · {scenario(p.scenario)}</small>
            </div>
            {open === p.id ? (
              <div>
                <b>{t("part.sb.orderSends")}</b>
                <pre style={{ whiteSpace: "pre-wrap", fontSize: 12 }}>{JSON.stringify(p.order, null, 2)}</pre>
                <b>{t("part.sb.reportBack")}</b>
                <pre style={{ whiteSpace: "pre-wrap", fontSize: 12 }}>{JSON.stringify(p.report, null, 2)}</pre>
                <button className="btn ghost" onClick={() => setText(JSON.stringify(p.report, null, 2))}>{t("part.sb.copyReport")}</button>{" "}
                <button className="btn ghost" onClick={() => setOpen("")}>{t("clin.msg.hide")}</button>
              </div>
            ) : <div><button className="btn ghost" onClick={() => setOpen(p.id)}>{t("part.sb.showMessages")}</button></div>}
          </div>
        ))}
      </Card>

      <Card title={t("part.sb.checkTitle")}>
        <p>{t("part.sb.checkText")}</p>
        <textarea className="field" aria-label={t("part.sb.resource")} rows={10} value={text} onChange={(e) => setText(e.target.value)} style={{ width: "100%", fontFamily: "monospace" }} />
        <div style={{ marginTop: 8 }}><button className="btn" disabled={!text.trim()} onClick={() => void run()}>{t("part.sb.checkIt")}</button></div>
        {check && (
          <div role="status" style={{ marginTop: 8 }}>
            <Pill kind={check.result === "accepted" ? "ok" : "warn"}>{check.result === "accepted" ? t("part.sb.wouldAcceptCap") : t("part.sb.wouldHoldCap")}</Pill>
            {check.issues.length > 0 && <ul>{check.issues.map((i, n) => <li key={n}><code>{i.path || "(resource)"}</code>: {i.text}</li>)}</ul>}
          </div>
        )}
      </Card>
    </>
  );
}

