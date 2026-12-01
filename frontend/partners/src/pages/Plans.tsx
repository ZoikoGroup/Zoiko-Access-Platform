import { useState } from "react";
import { addPlan, addPlanMember, changePlan, checkEntitlement, endPlanMember, getPlanMembers, getPlans } from "../api";
import type { Entitlement, Plan } from "../types";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { Gate, useLoad } from "../useLoad";

const WHY: Record<string, MessageKey> = {
  covered: "part.claim.cCovered", no_member: "part.claim.cNoMember", member_ended: "part.plan.ended",
  outside_dates: "part.plan.outside", plan_inactive: "part.plan.off",
  not_covered: "part.plan.notIn",
};

function problem(err: unknown, fallback: string): string {
  const code = (err as { code?: string }).code;
  return code === "CONFLICT_VERSION" ? t("part.plan.exists")
    : code === "VALIDATION_FAILED" ? t("part.plan.checkFields")
    : err instanceof Error ? err.message : fallback;
}

function AddPlan({ onDone }: { onDone: () => void }) {
  const [code, setCode] = useState("");
  const [name, setName] = useState("");
  const [cats, setCats] = useState("general_physician");
  const [share, setShare] = useState("0");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      await addPlan({ code, name, covered_categories: cats.split(/[\s,;]+/).filter(Boolean), copay_percent: Number(share) });
      setCode(""); setName(""); onDone();
    } catch (err) { setError(problem(err, t("part.plan.couldNotAdd"))); }
    finally { setBusy(false); }
  }
  return (
    <form className="ref-form" onSubmit={(e) => void submit(e)}>
      <label>{t("part.plan.code")}<input className="field" value={code} onChange={(e) => setCode(e.target.value.toUpperCase())} required maxLength={20} /></label>
      <label>{t("part.plan.name")}<input className="field" value={name} onChange={(e) => setName(e.target.value)} required maxLength={80} /></label>
      <label>{t("part.plan.covers")}<input className="field" value={cats} onChange={(e) => setCats(e.target.value)} required /></label>
      <label>{t("part.plan.pays")}<input className="field" type="number" min={0} max={100} value={share} onChange={(e) => setShare(e.target.value)} required /></label>
      {error && <div className="error" role="alert">{error}</div>}
      <button className="btn" type="submit" disabled={busy || !code || !name}>{busy ? t("part.adding") : t("part.plan.add")}</button>
    </form>
  );
}

function PlanRow({ p, onDone }: { p: Plan; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  async function toggle() {
    setBusy(true);
    try { await changePlan(p.id, { active: !p.active }); onDone(); } finally { setBusy(false); }
  }
  return (
    <div className="appt">
      <div className="info">
        <b>{p.code}: {p.name} <Pill kind={p.active ? "ok" : "warn"}>{p.active ? t("part.plan.on") : t("part.plan.offShort")}</Pill></b>
        <small>{t("part.plan.coversLine", { cats: p.covered_categories.join(", "), pct: p.copay_percent })}</small>
      </div>
      <button className="btn ghost" disabled={busy} onClick={() => void toggle()}>{p.active ? t("part.plan.switchOff") : t("part.plan.switchOn")}</button>
    </div>
  );
}

function AddMember({ plans, onDone }: { plans: Plan[]; onDone: () => void }) {
  const [plan, setPlan] = useState(plans[0]?.code ?? "");
  const [memberId, setMemberId] = useState("");
  const [from, setFrom] = useState("");
  const [until, setUntil] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      await addPlanMember({ plan, member_id: memberId, ...(from ? { valid_from: from } : {}), ...(until ? { valid_until: until } : {}) });
      setMemberId(""); onDone();
    } catch (err) { setError(problem(err, t("part.plan.couldNotAddMember"))); }
    finally { setBusy(false); }
  }
  if (plans.length === 0) return <div className="empty">{t("part.plan.addFirst")}</div>;
  return (
    <form className="ref-form" onSubmit={(e) => void submit(e)}>
      <label>{t("part.plan.plan")}<select value={plan} onChange={(e) => setPlan(e.target.value)}>{plans.map((p) => <option key={p.id} value={p.code}>{p.code}</option>)}</select></label>
      <label>{t("part.plan.memberNo")}<input className="field" value={memberId} onChange={(e) => setMemberId(e.target.value)} required /></label>
      <label>{t("part.plan.from")}<input className="field" type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
      <label>{t("part.plan.until")}<input className="field" type="date" value={until} onChange={(e) => setUntil(e.target.value)} /></label>
      {error && <div className="error" role="alert">{error}</div>}
      <button className="btn" type="submit" disabled={busy || !memberId}>{busy ? t("part.adding") : t("part.plan.addMember")}</button>
    </form>
  );
}

function Check() {
  const [memberId, setMemberId] = useState("");
  const [category, setCategory] = useState("general_physician");
  const [on, setOn] = useState("");
  const [answer, setAnswer] = useState<Entitlement | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(""); setAnswer(null);
    try { setAnswer(await checkEntitlement(memberId, category, on || undefined)); }
    catch (err) { setError(problem(err, t("part.claim.couldNotCheck"))); }
    finally { setBusy(false); }
  }
  return (
    <form className="ref-form" onSubmit={(e) => void submit(e)}>
      <label>{t("part.plan.memberNo")}<input className="field" value={memberId} onChange={(e) => setMemberId(e.target.value)} required /></label>
      <label>{t("part.plan.kind")}<input className="field" value={category} onChange={(e) => setCategory(e.target.value)} required /></label>
      <label>{t("part.plan.onDay")}<input className="field" type="date" value={on} onChange={(e) => setOn(e.target.value)} /></label>
      {error && <div className="error" role="alert">{error}</div>}
      <button className="btn" type="submit" disabled={busy || !memberId || !category}>{busy ? t("common.checking") : t("part.claim.checkCover")}</button>
      {answer && (
        <div className={answer.covered ? "success" : "notice"} role="status" data-testid="entitlement-answer">
          {WHY[answer.reason] ? t(WHY[answer.reason]) : answer.reason}
          {answer.covered && ` ${t("part.plan.under", { plan: answer.plan ?? "", pct: answer.copay_percent ?? 0 })}`}
        </div>
      )}
    </form>
  );
}

export function Plans() {
  const [n, setN] = useState(0);
  return <PlansInner key={n} onChanged={() => setN(n + 1)} />;
}

function PlansInner({ onChanged }: { onChanged: () => void }) {
  const plans = useLoad(getPlans, 60_000);
  const members = useLoad(getPlanMembers, 60_000);
  return (
    <>
      <div className="hero"><div>
        <h1>{t("part.nav.plans")}</h1>
        <p>{t("part.plan.lead")}</p>
      </div></div>
      <div className="grid">
        <Card title={t("part.claim.checkCover")}><Check /></Card>
        <Card title={t("part.plan.yours")}>
          <Gate result={plans}>{(rows) => rows.length === 0 ? <div className="empty">{t("part.plan.none")}</div> : rows.map((p) => <PlanRow key={p.id} p={p} onDone={onChanged} />)}</Gate>
        </Card>
        <Card title={t("part.plan.addTitle")}><AddPlan onDone={onChanged} /></Card>
        <Card title={t("part.plan.members")}>
          <Gate result={members}>
            {(rows) => rows.length === 0 ? <div className="empty">{t("part.plan.noMembers")}</div> : rows.map((m) => (
              <div className="appt" key={m.id}>
                <div className="info">
                  <b>{m.member} <Pill kind={m.state === "active" ? "ok" : "info"}>{m.state === "active" ? t("part.plan.enrolled") : t("part.plan.endedShort")}</Pill></b>
                  <small>{t("part.plan.planName", { plan: m.plan })}{m.valid_from ? ` ${t("part.plan.fromDate", { date: m.valid_from })}` : ""}{m.valid_until ? ` ${t("part.plan.untilDate", { date: m.valid_until })}` : ""}</small>
                </div>
                {m.state === "active" && <button className="btn ghost" onClick={() => void endPlanMember(m.id).then(onChanged)}>{t("part.plan.end")}</button>}
              </div>
            ))}
          </Gate>
        </Card>
        <Card title={t("part.plan.addMemberTitle")}>
          <Gate result={plans}>{(rows) => <AddMember plans={rows} onDone={onChanged} />}</Gate>
        </Card>
      </div>
    </>
  );
}
