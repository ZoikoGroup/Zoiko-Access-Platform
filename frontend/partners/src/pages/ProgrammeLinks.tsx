import { useState } from "react";
import { getProgrammeActivity, getProgrammeCodes, issueProgrammeCode, revokeProgrammeCode } from "../api";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { Gate, useLoad } from "../useLoad";

const STATE: Record<string, { text: MessageKey; kind: "ok" | "warn" | "info" }> = {
  issued: { text: "part.code.notUsed", kind: "warn" }, redeemed: { text: "part.code.linked", kind: "ok" }, revoked: { text: "part.code.revoked", kind: "info" },
};

function Codes() {
  const [n, setN] = useState(0);
  const [fresh, setFresh] = useState("");     // kept here so it survives the reload
  return <CodesInner key={n} fresh={fresh} setFresh={setFresh} onChanged={() => setN(n + 1)} />;
}

function CodesInner({ onChanged, fresh, setFresh }: { onChanged: () => void; fresh: string; setFresh: (s: string) => void }) {
  const list = useLoad(getProgrammeCodes, 60_000);
  const [member, setMember] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function make() {
    setBusy(true); setError(""); setFresh("");
    try { const made = await issueProgrammeCode(member.trim()); setFresh(`${made.member_ref}: ${made.code}`); setMember(""); onChanged(); }
    catch (e) {
      const code = (e as { code?: string }).code;
      setError(code === "VALIDATION_FAILED" ? t("part.code.notMember")
        : code === "CONFLICT_VERSION" ? t("part.code.alreadyLinked")
        : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }
  async function revoke(ref: string) {
    setBusy(true); setError("");
    try { await revokeProgrammeCode(ref); onChanged(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <Card title={t("part.code.inviteTitle")}>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        <input className="field" aria-label={t("part.code.memberRef")} placeholder={t("part.code.memberRefPh")} value={member} onChange={(e) => setMember(e.target.value)} style={{ flex: 1, minWidth: 200 }} />
        <button className="btn" disabled={busy || member.trim().length < 3} onClick={() => void make()}>{t("part.code.make")}</button>
      </div>
      <small>{t("part.code.giveIt")}</small>
      {fresh && <div className="success" role="status">{t("part.code.shownOnce", { what: fresh })}</div>}
      {error && <div className="error" role="alert">{error}</div>}
      <Gate result={list}>
        {(d) => d.length === 0 ? <div className="empty">{t("part.code.none")}</div> : d.map((c) => (
          <div className="appt" key={c.id}>
            <div className="info"><b>{c.member_ref} <Pill kind={STATE[c.state]?.kind ?? "info"}>{STATE[c.state] ? t(STATE[c.state].text) : c.state}</Pill></b></div>
            {(c.state === "issued" || c.state === "redeemed") && <button className="btn ghost" disabled={busy} onClick={() => void revoke(c.member_ref)}>{t("part.code.revoke")}</button>}
          </div>
        ))}
      </Gate>
    </Card>
  );
}

export function ProgrammeLinks() {
  const activity = useLoad(getProgrammeActivity, 120_000);
  return (
    <>
      <Card title={t("part.code.byMonth")}>
        <Gate result={activity}>
          {(a) => (
            <>
              <small>{t("part.code.totals")} {a.linked === null ? t("part.code.fewerLinked", { k: a.min_group }) : t("part.code.linkedN", { n: a.linked })} {t("part.code.monthRule", { k: a.min_group })}</small>
              {a.months.length === 0 ? <div className="empty">{t("part.code.nothing")}</div> : a.months.map((m) => (
                <div className="appt" key={m.month}>
                  <div className="info">
                    <b>{m.month}</b>
                    <small>{m.hidden ? t("part.code.monthHidden", { k: a.min_group }) : t("part.code.monthCounts", { booked: m.bookings ?? 0, attended: m.visits ?? 0 })}</small>
                  </div>
                </div>
              ))}
            </>
          )}
        </Gate>
      </Card>
      <Codes />
    </>
  );
}
