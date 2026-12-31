import { useCallback, useEffect, useState } from "react";
import { getErrorBudget, getSlo, type Budget, type ErrorBudget, type SloReport, type Indicator } from "../api";
import { Card, Pill } from "../ui";

import { t, translated } from "@shared/i18n";
function pct(v: number | null): string {
  return v === null ? t("plat.serviceLevels.noRequestsYet") : `${(v * 100).toFixed(2)}%`;
}

function Verdict({ i }: { i: Indicator }) {
  if (i.meeting === null) return <Pill kind="info">{t("plat.serviceLevels.noVerdict")}</Pill>;
  return i.meeting ? <Pill kind="ok">{t("plat.serviceLevels.meetingTheTarget")}</Pill> : <Pill kind="bad">{t("plat.serviceLevels.missingTheTarget")}</Pill>;
}

const BUDGET_STATE: Record<Budget["state"], { text: string; kind: "ok" | "warn" | "bad" | "info" }> = translated({
  healthy: { text: "plat.serviceLevels.healthy", kind: "ok" },
  warning: { text: "plat.serviceLevels.threeQuartersUsed", kind: "warn" },
  exhausted: { text: "plat.serviceLevels.usedUpReleasesHeld", kind: "bad" },
  not_enough_traffic: { text: "plat.serviceLevels.notEnoughTrafficTo", kind: "info" },
});

/** The 30-day error budget, burn rates, and each alert with its runbook (DEV-388). */
function BudgetCard() {
  const [b, setB] = useState<ErrorBudget | null>(null);
  useEffect(() => { void getErrorBudget().then(setB).catch(() => setB(null)); }, []);
  if (!b) return null;
  const row = (name: string, x: Budget) => (
    <div className="appt" key={name}><div className="info">
      <b>{name} <Pill kind={BUDGET_STATE[x.state].kind}>{BUDGET_STATE[x.state].text}</Pill></b>
      <small>{x.failures} of {x.allowed_failures} allowed failures in {x.requests} requests ({Math.round(x.used * 100)}% used, target {(x.target * 100).toFixed(1)}%).</small>
    </div></div>
  );
  return (
    <Card title={t("plat.serviceLevels.errorBudgetLastWindow", { window_days: b.window_days })} sub={t("plat.serviceLevels.allWebProcessesKept")}>
      {row(t("plat.serviceLevels.availability"), b.budgets.availability)}
      {row(t("plat.serviceLevels.speed"), b.budgets.latency)}
      {b.journey && (
        <div className="appt" data-testid="journey-sli"><div className="info">
          <b>{t("plat.serviceLevels.journey")} <Pill kind={BUDGET_STATE[b.journey.state].kind}>{b.journey.state === "exhausted" ? t("plat.serviceLevels.journeyUsedUp") : BUDGET_STATE[b.journey.state].text}</Pill></b>
          <small>{t("plat.serviceLevels.journeyCounts", { failures: b.journey.failures, runs: b.journey.runs, pct: Math.round(b.journey.used * 100), target: (b.journey.target * 100).toFixed(0) })}</small>
          <small>{b.journey.last_run === null ? t("plat.serviceLevels.journeyNone") : b.journey.last_run.ok ? t("plat.serviceLevels.journeyLastOk", { at: b.journey.last_run.at.slice(11, 16) }) : t("plat.serviceLevels.journeyLastFailed", { at: b.journey.last_run.at.slice(11, 16), step: b.journey.last_run.failed_step })}</small>
        </div></div>
      )}
      <p><small>{t("plat.serviceLevels.burn", { e1: b.burn.last_hour.availability, s1: b.burn.last_hour.latency, e6: b.burn.last_6_hours.availability, s6: b.burn.last_6_hours.latency })}</small></p>
      {b.alerts.length === 0 ? <p><Pill kind="ok">{t("plat.serviceLevels.noAlerts")}</Pill></p> : b.alerts.map((a) => (
        <div key={a.alert} className="error" role="alert"><b>{a.alert}</b>{t("plat.serviceLevels.follow")} <code>{a.runbook}</code></div>
      ))}
      {!b.recording && <div className="notice">{t("plat.serviceLevels.requestCountingIsOff")}</div>}
      <div className="appt" style={{ marginTop: 8 }}><div className="info">
        <b>{t("plat.serviceLevels.journeys")}</b>
        {Object.keys(b.journeys ?? {}).length === 0 ? <small>{t("plat.serviceLevels.journeysNone")}</small>
          : Object.entries(b.journeys ?? {}).map(([name, j]) => (
            <small key={name}>
              <Pill kind={j.state === "below_target" ? "warn" : "ok"}>{name === "find_care" || name === "sign_in" ? t(`plat.serviceLevels.journey.${name}`) : name}</Pill>{" "}
              {t("plat.serviceLevels.journeyRuns", { good: j.good, runs: j.runs, share: j.share === null ? "-" : (j.share * 100).toFixed(1) })}
              {t("plat.serviceLevels.journeyTarget", { target: (j.target * 100).toFixed(0) })}
              {j.state === "below_target" && t("plat.serviceLevels.journeyBelow")}
              {j.state === "not_enough_runs" && t("plat.serviceLevels.journeyTooFew")}
              {j.last_failed_step && t("plat.serviceLevels.journeyLastFailedStep", { step: j.last_failed_step })}
            </small>
          ))}
      </div></div>
      {b.rate_limits && (
        <div className="appt" style={{ marginTop: 8 }}>
          <div className="info">
            <b>
              Rate limits (last {b.rate_limits.window_minutes} minutes){" "}
              <Pill kind={b.rate_limits.active_throttles > 0 ? "warn" : "ok"}>
                {b.rate_limits.active_throttles > 0
                  ? `${b.rate_limits.active_throttles} throttled`
                  : t("plat.serviceLevels.noneThrottled")}
              </Pill>
            </b>
            <small>
              Mode: {b.rate_limits.mode}.{" "}
              {Object.entries(b.rate_limits.limits)
                .map(([k, lim]) => `${k} ${b.rate_limits?.throttled_by_kind[k] ?? 0} over ${lim}/m`)
                .join(" · ")}
            </small>
          </div>
        </div>
      )}
      <p><small>Runbooks: {b.runbooks.map((r) => <code key={r} style={{ marginInlineEnd: 8 }}>{r.replace("docs/runbooks/", "")}</code>)}</small></p>
    </Card>
  );
}

/** How the service is doing against its two proposed targets, as seen by one web process. */
export function ServiceLevels() {
  const [data, setData] = useState<SloReport | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setData(await getSlo()); setError(""); }
    catch (e) { setError(e instanceof Error ? e.message : t("common.couldNotLoad")); }
  }, []);
  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 15_000);
    return () => clearInterval(timer);
  }, [load]);
  return (
    <>
      <div className="hero"><div>
        <h1>{t("plat.serviceLevels.serviceLevels")}</h1>
        <p>{t("plat.serviceLevels.intro", { ms: data ? data.targets.latency_seconds * 1000 : 750 })}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <BudgetCard />
      {data && (
        <div className="grid">
          {data.windows.map((w) => (
            <Card key={w.window_minutes} title={t("plat.serviceLevels.lastWindowMinutesMinutes", { window_minutes: w.window_minutes })} sub={t(w.requests === 1 ? "plat.serviceLevels.requestsOne" : "plat.serviceLevels.requestsMany", { count: w.requests })}>
              <div className="appt"><div className="info">
                <b>{t("plat.serviceLevels.availability")} <Verdict i={w.availability} /></b>
                <small>{pct(w.availability.value)} of requests succeeded (target {pct(w.availability.target)}). Error budget burning at {w.availability.burn_rate ?? "-"}x the allowed rate.</small>
              </div></div>
              <div className="appt"><div className="info">
                <b>{t("plat.serviceLevels.speed")} <Verdict i={w.latency} /></b>
                <small>{pct(w.latency.value)} answered within {data.targets.latency_seconds * 1000} ms (target {pct(w.latency.target)}). Burn rate {w.latency.burn_rate ?? "-"}x.</small>
              </div></div>
            </Card>
          ))}
          <Card title={t("plat.serviceLevels.busiestRoutes")} sub={t("plat.serviceLevels.urlPatternsOnlyNo")}>
            {data.routes.length === 0 ? <div className="empty">{t("part.req.none")}</div> : data.routes.map((r) => (
              <div key={r.route} className="appt"><div className="info">
                <b>{r.route}</b>
                <small>{t(r.requests === 1 ? "plat.serviceLevels.requestsOne" : "plat.serviceLevels.requestsMany", { count: r.requests })}, {t(r.server_errors === 1 ? "plat.serviceLevels.errorsOne" : "plat.serviceLevels.errorsMany", { count: r.server_errors })}, {t("plat.serviceLevels.meanMs", { ms: (r.mean_seconds * 1000).toFixed(0) })}</small>
              </div></div>
            ))}
          </Card>
          <Card title={t("plat.serviceLevels.textMessages")} sub={t("plat.serviceLevels.countsOnlyNoNumber")}>
            <div className="appt"><div className="info">
              <b>Provider: {data.texts.provider} <Pill kind={data.texts.breaker === "open" ? "bad" : "ok"}>{data.texts.breaker === "open" ? t("plat.serviceLevels.pausedAfterRepeatedFailures") : t("plat.serviceLevels.sendingNormally")}</Pill></b>
              <small>{data.texts.breaker === "open" && data.texts.open_until ? t("plat.serviceLevels.pausedUntilVUtc", { v: data.texts.open_until.slice(11, 16) }) : ""}{t(data.texts.times_opened === 1 ? "plat.serviceLevels.pausedOne" : "plat.serviceLevels.pausedMany", { failures: data.texts.failures_in_a_row, count: data.texts.times_opened })}</small>
              <small>{t("plat.serviceLevels.textCounts", { queued: data.texts.queue.queued ?? 0, sent: data.texts.queue.sent ?? 0, failed: data.texts.queue.failed ?? 0, rejected: data.texts.rejected ?? 0, unconfirmed: data.texts.unconfirmed ?? 0, delivered: data.texts.receipts.delivered ?? 0, undelivered: data.texts.receipts.undelivered ?? 0, lost: data.texts.receipts.failed ?? 0 })}</small>
            </div></div>
          </Card>
          {data.email && (
            <Card title={t("plat.serviceLevels.emailTitle")} sub={t("plat.serviceLevels.countsOnlyNoAddress")}>
              <div className="appt"><div className="info">
                <b>{t("plat.serviceLevels.emailServer")} <Pill kind={data.email.breaker === "open" ? "bad" : "ok"}>{data.email.breaker === "open" ? t("plat.serviceLevels.pausedAfterRepeatedFailures") : t("plat.serviceLevels.sendingNormally")}</Pill></b>
                {data.email.breaker === "open" && data.email.open_until && <small>{t("plat.serviceLevels.emailPausedUntil", { v: data.email.open_until.slice(11, 16) })}</small>}
                <small>{t("plat.serviceLevels.emailCounts", { waiting: data.email.waiting, opened: data.email.times_opened })}</small>
              </div></div>
            </Card>
          )}
          {data.push && (
            <Card title={t("plat.serviceLevels.pushTitle")} sub={t("plat.serviceLevels.countsOnlyNoAddress")}>
              <div className="appt"><div className="info">
                <b>{t("plat.serviceLevels.pushService")} <Pill kind={data.push.breaker === "open" ? "bad" : "ok"}>{data.push.breaker === "open" ? t("plat.serviceLevels.pausedAfterRepeatedFailures") : t("plat.serviceLevels.sendingNormally")}</Pill></b>
                {data.push.breaker === "open" && data.push.open_until && <small>{t("plat.serviceLevels.pushPausedUntil", { v: data.push.open_until.slice(11, 16) })}</small>}
                <small>{t("plat.serviceLevels.pushCounts", { waiting: data.push.waiting, opened: data.push.times_opened })}</small>
              </div></div>
            </Card>
          )}
          {data.breaker_history && (
            <Card title={t("plat.serviceLevels.historyTitle")} sub={t("plat.serviceLevels.historySub")}>
              {data.breaker_history.length === 0 ? <div className="empty">{t("plat.serviceLevels.historyNone")}</div>
                : data.breaker_history.map((h) => (
                  <div key={`${h.service}-${h.at}-${h.kind}`} className="appt"><div className="info">
                    <b>{h.service === "email" ? t("plat.serviceLevels.histEmail") : h.service === "push" ? t("plat.serviceLevels.histPush") : t("plat.serviceLevels.histTexts")} <Pill kind={h.kind === "opened" ? "bad" : "ok"}>{h.kind === "opened" ? t("plat.serviceLevels.histOpened") : t("plat.serviceLevels.histClosed")}</Pill></b>
                    <small>{h.at.slice(0, 16).replace("T", " ")} UTC{h.kind === "opened" ? t("plat.serviceLevels.histFailures", { n: h.failures }) : h.seconds_open != null ? t("plat.serviceLevels.histDown", { m: Math.max(1, Math.round(h.seconds_open / 60)) }) : ""}</small>
                  </div></div>
                ))}
            </Card>
          )}
          <Card title={t("plat.serviceLevels.whatTheseNumbersDo")}>
            {data.limits.map((l) => <div key={l} className="appt"><div className="info"><small>{l}</small></div></div>)}
          </Card>
        </div>
      )}
    </>
  );
}
