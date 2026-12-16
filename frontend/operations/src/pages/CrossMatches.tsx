import { useCallback, useEffect, useState } from "react";
import { answerCrossMatch, getCrossMatching, setCrossMatching, type CrossCase } from "../api";
import { Card, Pill, type PillKind } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const STATE: Record<CrossCase["state"], { text: MessageKey; kind: PillKind }> = {
  open: { text: "ops.cross.open", kind: "warn" },
  confirmed: { text: "ops.cross.confirmed", kind: "ok" },
  not_same: { text: "ops.cross.notSame", kind: "info" },
};
const FACTOR: Record<string, MessageKey> = {
  birth_date: "ops.cross.birthDate", surname: "ops.cross.surname", phone: "ops.cross.phone",
  given_name: "ops.cross.givenName", postcode: "ops.cross.postcode", email: "ops.cross.email",
};
const BAND: Record<CrossCase["score"]["band"], { text: MessageKey; kind: PillKind }> = {
  strong: { text: "ops.cross.bandStrong", kind: "ok" },
  possible: { text: "ops.cross.bandPossible", kind: "warn" },
  weak: { text: "ops.cross.bandWeak", kind: "info" },
  below: { text: "ops.cross.bandBelow", kind: "info" },
};
const OUTCOME: Record<CrossCase["score"]["reasons"][number]["outcome"], MessageKey> = {
  agree: "ops.cross.agree", disagree: "ops.cross.disagree", unknown: "ops.cross.unknown",
};
const signed = (n: number) => (n > 0 ? `+${n.toFixed(1)}` : n.toFixed(1));

/** The score and, detail by detail, what made it (DEV-621). A guide only: it never links. */
function Score({ c }: { c: CrossCase }) {
  const band = BAND[c.score.band];
  return (
    <>
      <small>
        <Pill kind={band.kind}>{t("ops.cross.score", { total: c.score.total.toFixed(1), band: t(band.text) })}</Pill>{" "}
        {c.score.reasons.map((r) => t(OUTCOME[r.outcome], { what: FACTOR[r.field] ? t(FACTOR[r.field]) : r.field, weight: signed(r.weight) })).join("; ")}
      </small>
      <small>{c.state === "not_same" ? t("ops.cross.rejected") : t("ops.cross.scoreNote")}</small>
    </>
  );
}

/** Possible matches between this clinic's patients and another organization's (DEV-363). */
export function CrossMatches() {
  const [data, setData] = useState<{ active: boolean; can_set: boolean; cases: CrossCase[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setData(await getCrossMatching()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  async function run(work: () => Promise<unknown>) {
    setBusy(true); setError("");
    try { await work(); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(false); }
  }
  return (
    <Card title={t("ops.cross.title")}
      sub={t("ops.cross.sub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {data === null ? <div className="empty">{error ? t("ops.cross.couldNotLoad") : t("common.loading")}</div> : (
        <>
          <div className="row">
            <Pill kind={data.active ? "ok" : "info"}>{data.active ? t("ops.cross.takingPart") : t("ops.cross.notTakingPart")}</Pill>
            {data.can_set && (
              <button className="btn ghost" disabled={busy} onClick={() => void run(() => setCrossMatching(!data.active))}>
                {data.active ? t("ops.cross.stop") : t("ops.cross.takePart")}
              </button>
            )}
            {!data.can_set && <small>{t("ops.cross.adminOnly")}</small>}
          </div>
          {data.cases.length === 0 ? <div className="empty">{t("ops.cross.none")}</div> : data.cases.map((c) => (
            <div key={c.id} className="appt">
              <div className="info">
                <b>{t("ops.cross.yourPatient", { initials: c.patient.initials || "?" })}{c.patient.birth_year ? `, ${t("ops.cross.born", { year: c.patient.birth_year })}` : ""} <Pill kind={STATE[c.state].kind}>{t(STATE[c.state].text)}</Pill></b>
                <small>{t("ops.cross.theSame", { what: c.factors.map((f) => (FACTOR[f] ? t(FACTOR[f]) : f)).join(", ") })}{c.other_organization ? ` ${t("ops.cross.alsoKnown", { org: c.other_organization })}` : ""}</small>
                {c.score && <Score c={c} />}
                <small>{c.my_answer ? t("ops.cross.youSaid", { answer: c.my_answer === "same" ? t("ops.cross.answerSame") : t("ops.cross.answerNotSame") }) : t("ops.cross.notAnswered")} {c.their_answer_given ? t("ops.cross.theyAnswered") : t("ops.cross.theyHaveNot")}</small>
              </div>
              {c.state === "open" && !c.my_answer && (
                <div className="row">
                  <button className="btn" disabled={busy} onClick={() => void run(() => answerCrossMatch(c.id, "same"))}>{t("ops.cross.samePerson")}</button>
                  <button className="btn ghost" disabled={busy} onClick={() => void run(() => answerCrossMatch(c.id, "not_same"))}>{t("ops.cross.notTheSame")}</button>
                </div>
              )}
            </div>
          ))}
        </>
      )}
    </Card>
  );
}
