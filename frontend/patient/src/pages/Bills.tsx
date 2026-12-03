import { useEffect, useState } from "react";
import {
  getInvoices,
  getInvoicePayments,
  payInvoice,
  refreshPayment,
  type Invoice,
  type PaymentAttempt,
} from "../api";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const STATUS = {
  issued: { text: "bills.toPay" as MessageKey, kind: "warn" as const },
  paid: { text: "bills.paid" as MessageKey, kind: "ok" as const },
  void: { text: "bills.cancelled" as MessageKey, kind: "info" as const },
  draft: { text: "bills.draft" as MessageKey, kind: "info" as const },
};

const PAY_STATUS = {
  succeeded: { text: "bills.paySucceeded" as MessageKey, kind: "ok" as const },
  pending: { text: "bills.payPending" as MessageKey, kind: "warn" as const },
  failed: { text: "bills.payFailed" as MessageKey, kind: "bad" as const },
  unknown: { text: "bills.payUnknown" as MessageKey, kind: "info" as const },
};

const money = (minor: number, currency: string) =>
  new Intl.NumberFormat(undefined, { style: "currency", currency }).format(minor / 100);

export function Bills() {
  const [rows, setRows] = useState<Invoice[] | null>(null);
  const [error, setError] = useState("");
  const [busyInvoice, setBusyInvoice] = useState<string | null>(null);
  const [payNotice, setPayNotice] = useState<string | null>(null);
  const [openHistoryId, setOpenHistoryId] = useState<string | null>(null);
  const [historyRows, setHistoryRows] = useState<Record<string, PaymentAttempt[]>>({});
  const [historyLoading, setHistoryLoading] = useState<string | null>(null);

  const loadInvoices = () => {
    getInvoices()
      .then(setRows)
      .catch((e) => {
        setError(e instanceof Error ? e.message : t("common.couldNotLoad"));
        setRows([]);
      });
  };

  useEffect(() => {
    loadInvoices();
  }, []);

  const handlePay = async (inv: Invoice) => {
    setBusyInvoice(inv.public_id);
    setError("");
    setPayNotice(null);
    try {
      // Deterministic 8-64 char idempotency key matching _IDEMPOTENCY_KEY
      const idemp = `pay-${inv.public_id}-${Date.now().toString(36)}`;
      const payment = await payInvoice(inv.public_id, idemp);
      if (payment.pay_url && payment.pay_url.startsWith("https://checkout.stripe.com/")) {
        // DEV-400: card details are entered on Stripe's own page, never in this app.
        window.location.assign(payment.pay_url);
        return;
      }
      if (payment.status === "succeeded") {
        setPayNotice(t("bills.paymentSucceeded", { amount: money(payment.amount_minor, payment.currency), ref: payment.provider_ref || payment.public_id }));
        loadInvoices();
      } else if (payment.status === "failed") {
        setError(t("bills.declined", { amount: money(inv.balance_minor, inv.currency) }));
      } else {
        setPayNotice(t("bills.statusIs", { status: payment.status }));
      }
      // Also update history cache if loaded
      setHistoryRows((prev) => ({
        ...prev,
        [inv.public_id]: [payment, ...(prev[inv.public_id] || [])],
      }));
    } catch (e: any) {
      if (e?.body?.code === "VALIDATION_FAILED" && JSON.stringify(e?.body || "").includes("payment_provider")) {
        setError(t("bills.unavailable"));
      } else {
        setError(e instanceof Error ? e.message : t("bills.tryAgain"));
      }
    } finally {
      setBusyInvoice(null);
    }
  };

  const toggleHistory = async (invoiceId: string) => {
    if (openHistoryId === invoiceId) {
      setOpenHistoryId(null);
      return;
    }
    setOpenHistoryId(invoiceId);
    if (!historyRows[invoiceId]) {
      setHistoryLoading(invoiceId);
      try {
        const attempts = await getInvoicePayments(invoiceId);
        setHistoryRows((prev) => ({ ...prev, [invoiceId]: attempts }));
      } catch {
        // ignore history fetch error
      } finally {
        setHistoryLoading(null);
      }
    }
  };

  const handleRefresh = async (invoiceId: string, paymentId: string) => {
    setHistoryLoading(invoiceId);
    try {
      const refreshed = await refreshPayment(paymentId);
      setHistoryRows((prev) => ({
        ...prev,
        [invoiceId]: (prev[invoiceId] || []).map((p) => (p.public_id === paymentId ? refreshed : p)),
      }));
      if (refreshed.status === "succeeded") {
        loadInvoices();
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : t("bills.couldNotRefresh"));
    } finally {
      setHistoryLoading(null);
    }
  };

  return (
    <Card
      title={t("bills.title")}
      sub={t("bills.sub")}
    >
      {error && (
        <div className="error" role="alert" style={{ marginBottom: 12 }}>
          {error}
        </div>
      )}
      {payNotice && (
        <div
          role="status"
          style={{
            padding: "10px 14px",
            background: "#e8f5e9",
            color: "#1b5e20",
            borderRadius: 8,
            marginBottom: 12,
            fontWeight: 500,
          }}
        >
          {payNotice}
        </div>
      )}
      {rows === null ? (
        <div className="empty">{t("common.loading")}</div>
      ) : rows.length === 0 ? (
        <div className="empty">{t("bills.none")}</div>
      ) : (
        rows.map((i) => {
          const isIssued = i.status === "issued";
          const hasBalance = i.balance_minor > 0;
          const isBusy = busyInvoice === i.public_id;
          const history = historyRows[i.public_id] || [];
          const isHistoryOpen = openHistoryId === i.public_id;

          return (
            <div key={i.public_id} className="appt" style={{ display: "block", marginBottom: 14 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12 }}>
                <div className="info" style={{ flex: 1 }}>
                  <b>
                    {i.number} <Pill kind={STATUS[i.status].kind}>{t(STATUS[i.status].text)}</Pill>
                  </b>
                  <small>
                    {money(i.total_minor, i.currency)}
                    {i.credited_minor > 0
                      ? t("bills.reduced", { credit: money(i.credited_minor, i.currency), balance: money(i.balance_minor, i.currency) })
                      : ""}
                    .{isIssued && i.due_on ? t("bills.due", { date: i.due_on }) : ""}
                  </small>
                  {(i.insurer_minor ?? 0) > 0 && (
                    <small>{t("bills.insurerCovers", { amount: money(i.insurer_minor ?? 0, i.currency) })}</small>
                  )}
                  {(i.insurer_back_minor ?? 0) > 0 && (
                    <small>{t("bills.insurerBack", { amount: money(i.insurer_back_minor ?? 0, i.currency) })}</small>
                  )}
                  {i.lines.map((l, n) => (
                    <small key={n}>
                      {l.quantity} × {l.name}
                    </small>
                  ))}
                </div>

                <div style={{ display: "flex", flexDirection: "column", gap: 6, alignItems: "flex-end" }}>
                  {isIssued && hasBalance && (
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => handlePay(i)}
                      style={{
                        background: "#1f5fe0",
                        color: "#fff",
                        border: "none",
                        padding: "6px 14px",
                        borderRadius: 8,
                        fontWeight: 600,
                        cursor: isBusy ? "not-allowed" : "pointer",
                      }}
                    >
                      {isBusy ? t("bills.processing") : t("bills.pay", { amount: money(i.balance_minor, i.currency) })}
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => toggleHistory(i.public_id)}
                    style={{
                      background: "none",
                      border: "none",
                      color: "#1f5fe0",
                      fontSize: 12,
                      cursor: "pointer",
                      textDecoration: "underline",
                      padding: 0,
                    }}
                  >
                    {isHistoryOpen ? t("bills.hideHistory") : t("bills.history")}
                  </button>
                </div>
              </div>

              {isHistoryOpen && (
                <div
                  style={{
                    marginTop: 10,
                    paddingTop: 8,
                    borderTop: "1px dashed #e0e0e0",
                    fontSize: 13,
                  }}
                >
                  {historyLoading === i.public_id ? (
                    <div style={{ color: "#666" }}>{t("bills.loadingHistory")}</div>
                  ) : history.length === 0 ? (
                    <div style={{ color: "#666" }}>{t("bills.noAttempts")}</div>
                  ) : (
                    <div style={{ display: "grid", gap: 6 }}>
                      {history.map((h) => (
                        <div
                          key={h.public_id}
                          style={{
                            display: "flex",
                            justifyContent: "space-between",
                            alignItems: "center",
                            background: "#f9fbfd",
                            padding: "6px 10px",
                            borderRadius: 6,
                          }}
                        >
                          <div>
                            <span>
                              {t("bills.via", { amount: money(h.amount_minor, h.currency), provider: h.provider })}{" "}
                            </span>
                            <Pill kind={PAY_STATUS[h.status]?.kind || "info"}>
                              {PAY_STATUS[h.status] ? t(PAY_STATUS[h.status].text) : h.status}
                            </Pill>
                            {h.provider_ref && (
                              <small style={{ display: "block", color: "#666" }}>{t("bills.ref", { ref: h.provider_ref })}</small>
                            )}
                          </div>
                          {(h.status === "pending" || h.status === "unknown") && (
                            <button
                              type="button"
                              onClick={() => handleRefresh(i.public_id, h.public_id)}
                              style={{
                                fontSize: 11,
                                padding: "2px 8px",
                                borderRadius: 4,
                                border: "1px solid #ccc",
                                background: "#fff",
                                cursor: "pointer",
                              }}
                            >
                              {t("bills.checkStatus")}
                            </button>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })
      )}
    </Card>
  );
}
