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

const SCENARIO: Record<string, string> = {
  normal: "A normal result",
  abnormal: "An abnormal result",
  critical: "A critical result (alerts the doctor)",
  corrected: "A corrected result (a new version)",
  held: "A message the intake holds (no SNOMED CT code)",
};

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
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Could not load synthetic patients"));
    loadOrders();
  }, []);

  function loadOrders() {
    getSandboxOrders()
      .then(setOrders)
      .catch((e: unknown) => setError(e instanceof Error ? e.message : "Could not load sandbox orders"));
  }

  async function run() {
    setError("");
    setCheck(null);
    try {
      setCheck(await checkSandboxMessage(text));
    } catch (e) {
      setError(
        (e as { code?: string }).code === "VALIDATION_FAILED"
          ? "The message is too large (64 KB at most)."
          : e instanceof Error
          ? e.message
          : "That did not work"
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
      setOrderNotice(`Test order ${res.order.ref_no} dispatched from Pretend Clinic UK.`);
      loadOrders();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create sandbox order");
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
      setError(err instanceof Error ? err.message : "Failed to simulate review");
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
      setError(err instanceof Error ? err.message : "Failed to simulate cancellation");
    } finally {
      setActionPending(null);
    }
  }

  return (
    <>
      <Card title="Pretend Clinic UK: End-to-End Test Orders">
        <p>
          Simulate real orders dispatched from <b>Pretend Clinic UK</b> directly to your partner system (DEV-404).
          Each test order uses a synthetic patient with pre-granted consent. You can process the order in Incoming Requests,
          deliver test results via FHIR or the portal, and simulate doctor review here to verify your full end-to-end integration.
        </p>
        {orderNotice && <div style={{ color: "green", marginBottom: 12 }}>{orderNotice}</div>}
        {error && <div className="error" role="alert" style={{ marginBottom: 12 }}>{error}</div>}

        <form onSubmit={handleCreateOrder} style={{ display: "flex", flexWrap: "wrap", gap: 12, alignItems: "flex-end", marginBottom: 20 }}>
          <div>
            <label htmlFor="sandbox-patient" style={{ display: "block", fontSize: 13, fontWeight: "bold", marginBottom: 4 }}>Synthetic Patient</label>
            <select
              id="sandbox-patient"
              className="field"
              value={selectedPatient}
              onChange={(e) => setSelectedPatient(e.target.value)}
              style={{ padding: "6px 10px" }}
            >
              {(patients ?? []).map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name} ({SCENARIO[p.scenario] ?? p.scenario})
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="sandbox-kind" style={{ display: "block", fontSize: 13, fontWeight: "bold", marginBottom: 4 }}>Order Kind</label>
            <select
              id="sandbox-kind"
              className="field"
              value={selectedKind}
              onChange={(e) => setSelectedKind(e.target.value)}
              style={{ padding: "6px 10px" }}
            >
              <option value="lab_order">Laboratory Order</option>
              <option value="pharmacy_request">Pharmacy Request</option>
              <option value="homecare_referral">Home-Care Referral</option>
            </select>
          </div>

          <div>
            <label htmlFor="sandbox-test" style={{ display: "block", fontSize: 13, fontWeight: "bold", marginBottom: 4 }}>Diagnostic Test</label>
            <select
              id="sandbox-test"
              className="field"
              value={selectedTest}
              onChange={(e) => setSelectedTest(e.target.value)}
              style={{ padding: "6px 10px" }}
            >
              <option value="26604007">Full blood count (26604007)</option>
              <option value="27171005">Urinalysis (27171005)</option>
            </select>
          </div>

          <div>
            <label htmlFor="sandbox-urgency" style={{ display: "block", fontSize: 13, fontWeight: "bold", marginBottom: 4 }}>Urgency</label>
            <select
              id="sandbox-urgency"
              className="field"
              value={selectedUrgency}
              onChange={(e) => setSelectedUrgency(e.target.value)}
              style={{ padding: "6px 10px" }}
            >
              <option value="routine">Routine</option>
              <option value="urgent">Urgent</option>
            </select>
          </div>

          <button className="btn" type="submit" disabled={creating}>
            {creating ? "Dispatching..." : "Dispatch Order from Pretend Clinic"}
          </button>
        </form>

        <h4>Pretend Clinic Orders</h4>
        {!orders || orders.length === 0 ? (
          <p style={{ color: "#666" }}>No sandbox test orders created yet. Dispatch an order above to begin testing.</p>
        ) : (
          <div style={{ overflowX: "auto" }}>
            <table style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
              <thead>
                <tr style={{ borderBottom: "2px solid #ddd", textAlign: "left" }}>
                  <th style={{ padding: "8px 6px" }}>Ref No</th>
                  <th style={{ padding: "8px 6px" }}>Patient</th>
                  <th style={{ padding: "8px 6px" }}>Test / Item</th>
                  <th style={{ padding: "8px 6px" }}>Urgency</th>
                  <th style={{ padding: "8px 6px" }}>Status</th>
                  <th style={{ padding: "8px 6px" }}>Created</th>
                  <th style={{ padding: "8px 6px" }}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {orders.map((o) => (
                  <tr key={o.id} style={{ borderBottom: "1px solid #eee" }}>
                    <td style={{ padding: "8px 6px", fontFamily: "monospace" }}><b>{o.ref_no}</b></td>
                    <td style={{ padding: "8px 6px" }}>
                      {o.identity?.name ?? o.token}
                      <br />
                      <small style={{ color: "#777" }}>Born {o.identity?.birth_date ?? "unknown"}</small>
                    </td>
                    <td style={{ padding: "8px 6px" }}>{o.label}</td>
                    <td style={{ padding: "8px 6px" }}>
                      <Pill kind={o.urgency === "urgent" ? "warn" : "info"}>{o.urgency}</Pill>
                    </td>
                    <td style={{ padding: "8px 6px" }}>
                      <Pill kind={ORDER_STATE_KIND[o.state] ?? "info"}>{o.state.replace("_", " ")}</Pill>
                    </td>
                    <td style={{ padding: "8px 6px", color: "#666" }}>
                      {new Date(o.created_at).toLocaleString()}
                    </td>
                    <td style={{ padding: "8px 6px" }}>
                      {o.state === "result_available" && (
                        <button
                          className="btn small"
                          disabled={actionPending === o.id}
                          onClick={() => handleSimulateReview(o.id)}
                          style={{ marginRight: 6 }}
                        >
                          {actionPending === o.id ? "Reviewing..." : "Simulate Doctor Review"}
                        </button>
                      )}
                      {(o.state === "requested" || o.state === "accepted" || o.state === "in_progress") && (
                        <button
                          className="btn ghost small"
                          disabled={actionPending === o.id}
                          onClick={() => handleSimulateCancel(o.id)}
                          style={{ marginRight: 6 }}
                        >
                          {actionPending === o.id ? "Cancelling..." : "Simulate Cancel"}
                        </button>
                      )}
                      {o.state === "reviewed" && <span style={{ color: "green", fontSize: 12 }}>✓ Reviewed</span>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="Sandbox: Synthetic Patients">
        <p>
          Made-up patients for building and testing your connection. None is a real person and nothing here is stored.
          Each comes with the FHIR order Zoiko would send you and an example report you could send back, built with the same rules
          as the real intake (FHIR R4, UK Core).
        </p>
        {(patients ?? []).map((p) => (
          <div key={p.id} className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
            <div className="info">
              <b>{p.name} <Pill kind={p.expect === "held" ? "warn" : "ok"}>{p.expect === "held" ? "would be held" : "would be accepted"}</Pill></b>
              <small>{p.id} · born {p.birth_date} · {SCENARIO[p.scenario] ?? p.scenario}</small>
            </div>
            {open === p.id ? (
              <div>
                <b>Order Zoiko sends (ServiceRequest)</b>
                <pre style={{ whiteSpace: "pre-wrap", fontSize: 12 }}>{JSON.stringify(p.order, null, 2)}</pre>
                <b>Example report back (DiagnosticReport)</b>
                <pre style={{ whiteSpace: "pre-wrap", fontSize: 12 }}>{JSON.stringify(p.report, null, 2)}</pre>
                <button className="btn ghost" onClick={() => setText(JSON.stringify(p.report, null, 2))}>Copy the report into the checker</button>{" "}
                <button className="btn ghost" onClick={() => setOpen("")}>Hide</button>
              </div>
            ) : <div><button className="btn ghost" onClick={() => setOpen(p.id)}>Show the messages</button></div>}
          </div>
        ))}
      </Card>

      <Card title="Check a message">
        <p>Paste a FHIR resource your system produces. You will see whether Zoiko's intake would accept it or hold it for a person, and why. It is checked, then forgotten. Use synthetic data only.</p>
        <textarea className="field" aria-label="FHIR resource to check" rows={10} value={text} onChange={(e) => setText(e.target.value)} style={{ width: "100%", fontFamily: "monospace" }} />
        <div style={{ marginTop: 8 }}><button className="btn" disabled={!text.trim()} onClick={() => void run()}>Check it</button></div>
        {check && (
          <div role="status" style={{ marginTop: 8 }}>
            <Pill kind={check.result === "accepted" ? "ok" : "warn"}>{check.result === "accepted" ? "Would be accepted" : "Would be held"}</Pill>
            {check.issues.length > 0 && <ul>{check.issues.map((i, n) => <li key={n}><code>{i.path || "(resource)"}</code>: {i.text}</li>)}</ul>}
          </div>
        )}
      </Card>
    </>
  );
}

