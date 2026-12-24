import { useCallback, useEffect, useState } from "react";
import { formatDate, t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { ApiError, addCoverage, endCoverage, getSharing, setSharing, type CoverageRow, type ProfileRow, type SharingChoice, checkCover, getCoverChecks, type CoverCheck } from "../api";
import { Card, Pill } from "../ui";

const RESULT: Record<CoverCheck["result"], { text: MessageKey; kind: "ok" | "bad" | "warn" }> = {
  eligible: { text: "insurance.cover.eligible", kind: "ok" },
  not_eligible: { text: "insurance.cover.notEligible", kind: "bad" },
  unknown: { text: "insurance.cover.unknown", kind: "warn" },
};

/** Ask the insurer whether this policy covers a visit. The answer is what the insurer said, not a promise to pay. */
function CoverCheckPanel({ c }: { c: CoverageRow }) {
  const [checks, setChecks] = useState<CoverCheck[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { getCoverChecks(c.id).then(setChecks).catch(() => setChecks([])); }, [c.id]);
  async function ask() {
    setBusy(true); setError("");
    try { const made = await checkCover(c.id); setChecks([made, ...checks]); }
    catch (e) {
      setError(e instanceof ApiError && e.status === 429 ? t("insurance.cover.tooMany")
        : e instanceof Error ? e.message : t("insurance.cover.failed"));
    } finally { setBusy(false); }
  }
  const latest = checks[0];
  return (
    <div className="info">
      <button className="btn ghost" disabled={busy} onClick={() => void ask()} aria-label={t("insurance.cover.checkWith", { insurer: c.insurer })}>
        {busy ? t("insurance.cover.asking") : t("insurance.cover.check")}
      </button>
      {latest && (
        <small>
          <Pill kind={RESULT[latest.result].kind}>{t(RESULT[latest.result].text)}</Pill> {latest.reason_text}{latest.answered_by === "payer_plans" && <small> {latest.plan ? t("insurance.cover.fromPlan", { plan: latest.plan }) : t("insurance.cover.fromPlans")}</small>}
          {" "}{t("insurance.cover.checkedAt", { when: formatDate(latest.checked_at, { dateStyle: "medium", timeStyle: "short" }) })}{latest.fresh ? "" : ` ${t("insurance.cover.old")}`}
          {" "}{latest.disclaimer}
        </small>
      )}
      {error && <small className="error" role="alert">{error}</small>}
    </div>
  );
}

function Row({ c, onChanged }: { c: CoverageRow; onChanged: () => Promise<void> }) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  async function end() {
    setBusy(true);
    try { await endCoverage(c.id); await onChanged(); } finally { setBusy(false); setAsking(false); }
  }
  return (
    <div className="appt">
      <div className="info">
        <b>{c.insurer}</b>
        <small>{t("insurance.planLine", { plan: c.plan || t("insurance.noPlan"), last4: c.member_last4 })}</small>
        <small>
          {c.valid_from ? t("insurance.from", { date: c.valid_from }) : t("insurance.noStart")}
          {c.valid_until ? `, ${t("insurance.until", { date: c.valid_until })}` : `, ${t("insurance.noEnd")}`}
        </small>
      </div>
      <Pill kind={c.in_force ? "info" : "warn"}>{c.in_force ? t("insurance.current") : t("insurance.expired")}</Pill>
      {c.in_force && <CoverCheckPanel c={c} />}
      {!asking && <button className="btn ghost" onClick={() => setAsking(true)}>{t("insurance.remove")}</button>}
      {asking && (
        <span>
          <button className="btn" disabled={busy} onClick={() => void end()}>{t("insurance.yesRemove")}</button>{" "}
          <button className="btn ghost" onClick={() => setAsking(false)}>{t("family.keepIt")}</button>
        </span>
      )}
    </div>
  );
}

/** The plain reason a save was refused, from the field the server named (never a guess about the dates). */
export function insuranceProblem(err: unknown): string {
  if (!(err instanceof ApiError)) return err instanceof Error ? err.message : t("insurance.couldNotSave");
  if (err.status === 409) return t("insurance.tooMany");
  if (err.status === 403) return t("insurance.err.proxy");
  if (err.status !== 422) return err.message;
  const f = err.fields;
  if (f.includes("person")) return t("insurance.err.person");
  if (f.includes("insurer")) return t("insurance.err.insurer");
  if (f.includes("member_id")) return t("insurance.err.member");
  if (f.includes("valid_until") && f.length === 1) return t("insurance.err.until");
  if (f.includes("valid_from") || f.includes("valid_until")) return t("insurance.err.dates");
  if (f.includes("plan")) return t("insurance.err.plan");
  return t("insurance.checkDetails");
}

function AddForm({ onAdded, people }: { onAdded: () => Promise<void>; people: ProfileRow[] }) {
  const [insurer, setInsurer] = useState("");
  const [plan, setPlan] = useState("");
  const [member, setMember] = useState("");
  const [from, setFrom] = useState("");
  const [until, setUntil] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  // Insurance is added only to the login's own record: a guardian may read a child's, not write it
  // (the clinic records it). With several people reachable the server cannot guess, so name it.
  const several = people.length > 1;
  const own = people.find((x) => x.own)?.person ?? "";
  const chosen = several ? own : "";
  const guardianOnly = several && own === "";

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      await addCoverage({ insurer, plan, member_id: member, valid_from: from, valid_until: until, ...(chosen ? { person: chosen } : {}) });
      setInsurer(""); setPlan(""); setMember(""); setFrom(""); setUntil("");
      await onAdded();
    } catch (err) {
      setError(insuranceProblem(err));
    } finally { setBusy(false); }
  }

  return (
    <form className="profile-form" onSubmit={(e) => void submit(e)}>
      {several && <p className="sub" role="note">{guardianOnly ? t("insurance.noOwn") : t("insurance.ownOnly")}</p>}
      <label>{t("insurance.insurer")}
        <input value={insurer} maxLength={80} onChange={(e) => setInsurer(e.target.value)} required />
      </label>
      <label>{t("insurance.planLabel")}
        <input value={plan} maxLength={80} onChange={(e) => setPlan(e.target.value)} />
      </label>
      <label>{t("insurance.memberLabel")}
        <input value={member} maxLength={40} onChange={(e) => setMember(e.target.value)} required autoComplete="off" />
      </label>
      <label>{t("insurance.validFrom")}
        <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
      </label>
      <label>{t("insurance.validUntil")}
        <input type="date" value={until} onChange={(e) => setUntil(e.target.value)} />
      </label>
      {error && <div className="error" role="alert">{error}</div>}
      <div><button className="btn" type="submit" disabled={busy || guardianOnly || !insurer.trim() || !member.trim()}>
        {busy ? t("insurance.saving") : t("insurance.add")}
      </button></div>
    </form>
  );
}

function SharingCard({ people }: { people: ProfileRow[] }) {
  const [choices, setChoices] = useState<SharingChoice[] | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setChoices(await getSharing()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("insurance.couldNotLoadChoice")); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  async function choose(person: string, share: boolean) {
    setBusy(person); setError("");
    try { await setSharing(person, share); await load(); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.didNotWork")); }
    finally { setBusy(""); }
  }
  const nameOf = (person: string, i: number) => {
    const p = people.find((x) => x.person === person);
    const who = p ? (p.own ? t("pat.act.me") : p.name.trim() || t("pat.act.unnamed")) : "";
    return who ? t("insurance.letSeeNamed", { name: who }) : t("insurance.letSeePerson", { n: i + 1 });
  };
  if (choices === null || choices.length === 0) return error ? <div className="error" role="alert">{error}</div> : null;
  return (
    <Card title={t("insurance.whoCanSee")} sub={t("insurance.whoCanSeeSub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {choices.map((c, i) => (
        <label key={c.person} style={{ display: "block", margin: "8px 0" }}>
          <input type="checkbox" checked={c.share_with_staff} disabled={busy === c.person}
            onChange={(e) => void choose(c.person, e.target.checked)} />{" "}
          {choices.length > 1 ? nameOf(c.person, i) : t("insurance.letSeeMine")}
        </label>
      ))}
      <small>{t("insurance.staffSee")}</small>
    </Card>
  );
}

export function Insurance({ coverage, hasPatient, onChanged, people = [] }: {
  coverage: CoverageRow[]; hasPatient: boolean; onChanged: () => Promise<void>;
  people?: ProfileRow[];
}) {
  return (
    <>
      <div className="hero"><div>
        <h1>{t("insurance.title")}</h1>
        <p>{t("insurance.lead")}</p>
      </div></div>
      {!hasPatient && <div className="notice">{t("insurance.notLinked")}</div>}
      <div className="grid">
        <Card title={t("insurance.mine", { count: coverage.length })}>
          {coverage.length === 0
            ? <div className="empty">{t("insurance.none")}</div>
            : coverage.map((c) => <Row key={c.id} c={c} onChanged={onChanged} />)}
        </Card>
        {hasPatient && <SharingCard people={people} />}
        {hasPatient && <Card title={t("insurance.addTitle")}><AddForm onAdded={onChanged} people={people} /></Card>}
      </div>
    </>
  );
}
