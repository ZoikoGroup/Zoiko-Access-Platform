import { useEffect, useState } from "react";
import { language, t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { downloadMyData, getAccessLog, type AccessEntry, getDisclosures, type DisclosureEntry } from "../api";
import { Card, Pill } from "../ui";
import { RightsRequests } from "./RightsRequests";
import { WhoCanSee } from "./WhoCanSee";

// What each recorded action means, in plain words (keys: looked up when the screen is drawn).
const WHAT: Record<string, MessageKey> = {
  "read:person": "privacy.what.readPerson",
  "write:person": "privacy.what.writePerson",
  "read:booking": "privacy.what.readBooking",
  "write:booking": "privacy.what.writeBooking",
  "read:referral": "privacy.what.readReferral",
  "write:referral": "privacy.what.writeReferral",
  "read:coverage": "privacy.what.readCoverage",
  "write:coverage": "privacy.what.writeCoverage",
  "read:comms": "privacy.what.readComms",
  "read:evidence": "privacy.what.readEvidence",
};

const WHY: Record<string, MessageKey> = {
  DIRECT_CARE: "privacy.why.directCare",
  OPERATIONS: "privacy.why.operations",
  CONTINUITY_OF_CARE: "privacy.why.continuity",
  SELF_SERVICE: "privacy.why.self",
  PAYMENT_COVERAGE: "privacy.why.payment",
  SUPPORT: "privacy.why.support",
};

function when(iso: string): string {
  return new Date(iso).toLocaleString(language(), { day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
}

export function Privacy() {
  const [entries, setEntries] = useState<AccessEntry[] | null>(null);
  const [sent, setSent] = useState<DisclosureEntry[] | null>(null);
  const [error, setError] = useState("");
  const [preparing, setPreparing] = useState(false);

  async function download() {
    setPreparing(true); setError("");
    try { await downloadMyData(); }
    catch (e) { setError(e instanceof Error ? e.message : t("privacy.couldNotPrepare")); }
    finally { setPreparing(false); }
  }

  useEffect(() => {
    getAccessLog().then(setEntries).catch((e) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
    getDisclosures().then(setSent).catch((e) => setError(e instanceof Error ? e.message : "Could not load"));
  }, []);

  return (
    <>
      <div className="hero"><div>
        <h1>{t("privacy.title")}</h1>
        <p>{t("privacy.lead")}</p>
      </div></div>
      {error && <div className="error">{error}</div>}
      <WhoCanSee />
      <div className="grid">
        <RightsRequests />
        <Card title={t("privacy.downloadTitle")} sub={t("privacy.downloadSub")}>
          <button className="btn" disabled={preparing} onClick={() => void download()}>{preparing ? t("privacy.preparing") : t("privacy.downloadTitle")}</button>
          <small style={{ display: "block", marginTop: 8 }}>{t("privacy.notEncrypted")}</small>
        </Card>
        <Card title={entries ? t("privacy.whoLookedCount", { count: entries.length }) : t("privacy.whoLooked")}
          sub={t("privacy.whoLookedSub")}>
          {entries === null ? <div className="empty">{t("common.loading")}</div> : entries.length === 0 ? (
            <div className="empty">{t("privacy.nobody")}</div>
          ) : entries.map((e, i) => (
            <div className="appt" key={`${e.at}-${i}`}>
              <div className="info">
                <b>{e.who}</b>
                <small>{WHAT[e.operation] ? t(WHAT[e.operation]) : e.operation}{WHY[e.purpose] ? ` (${t(WHY[e.purpose])})` : ""}</small>
                <small>{when(e.at)}</small>
              </div>
              <Pill kind={e.allowed ? "info" : "bad"}>{e.allowed ? t("privacy.allowed") : t("privacy.blocked")}</Pill>
            </div>
          ))}
        </Card>
        <Card title={`Where my information was sent${sent ? ` (${sent.length})` : ""}`}
          sub="Each time your information went to another organization: a referral to another service, a request to a partner, a claim to an insurer. It shows who received it and what it was for, never the details themselves.">
          {sent === null ? <div className="empty">Loading…</div> : sent.length === 0 ? (
            <div className="empty">Nothing has been sent to another organization.</div>
          ) : sent.map((d) => (
            <div className="appt" key={`${d.kind}-${d.id}`}>
              <div className="info">
                <b>{d.to || "Another organization"}</b>
                <small>{d.what}</small>
                <small>{when(d.at)}</small>
              </div>
              <Pill kind={d.shared ? "ok" : "info"}>{d.shared ? "They can see the details" : "Details not shared"}</Pill>
            </div>
          ))}
        </Card>
      </div>
    </>
  );
}
