import { useState } from "react";
import { EmergencyReviews } from "./SafetyCards";
import { getCompliance } from "../api";
import type { Compliance as ComplianceData } from "../types";
import { Gate, useLoad } from "../useLoad";
import { Card, Pill, Table, timeOf } from "../ui";
import { t } from "@shared/i18n";

export function Compliance() {
  const result = useLoad(getCompliance);
  return <Gate result={result}>{(data) => <View data={data} />}</Gate>;
}

function View({ data }: { data: ComplianceData }) {
  const [onlyDenied, setOnlyDenied] = useState(false);
  const decisions = data.decisions.filter((d) => !onlyDenied || !d.allowed);
  const chain = data.chain;
  return (
    <>
      <div className="hero">
        <div>
          <h1>{t("ops.nav.compliance")}</h1>
          <p>{t("ops.compliance.lead")}</p>
        </div>
        <span className="spacer" />
        {chain && (chain.ok
          ? <Pill kind="ok">{t("ops.compliance.chainIntact", { count: chain.checked })}</Pill>
          : <Pill kind="bad">{t("ops.compliance.chainTampering", { seq: chain.bad_seq ?? 0, problem: chain.problem ?? "" })}</Pill>)}
      </div>

      <div className="grid cols-2">
        <Card title={t("ops.compliance.whoRefusedMost")} sub={t("ops.compliance.whoRefusedMostSub", { days: data.refused.days })}>
          <Table headers={[t("ops.dash.colWho"), t("ops.compliance.colRefused"), t("ops.compliance.colAllChecks")]} empty={t("ops.compliance.nobodyRefused")}
            rows={data.refused.by_person.map((p) => [p.actor, p.denied, p.total])} />
        </Card>
        <Card title={t("ops.compliance.refusedPerDay")} sub={t("ops.compliance.refusedPerDaySub")}>
          <Table headers={[t("ops.compliance.colDayUtc"), t("ops.compliance.colRefused"), t("ops.compliance.colAllChecks")]} empty={t("ops.compliance.noData")}
            rows={data.refused.by_day.map((x) => [x.day, x.denied, x.total])} />
        </Card>
      </div>

      <div className="grid"><EmergencyReviews /></div>
      <div className="grid">
        <Card title={t("ops.compliance.accessDecisionsTitle")} sub={t("ops.compliance.accessDecisionsSub")}
          action={
            <label style={{ fontSize: 13 }}>
              <input type="checkbox" checked={onlyDenied} onChange={(e) => setOnlyDenied(e.target.checked)} />{t("ops.compliance.deniedOnly")}
            </label>
          }>
          <Table headers={[t("ops.dash.colTimeUtc"), t("ops.dash.colWho"), t("ops.dash.colOperation"), t("ops.dash.colPurpose"), t("ops.dash.colResult"), t("ops.dash.colReason")]}
            empty={t("ops.compliance.noMatchingDecisions")}
            rows={decisions.map((d) => [
              timeOf(d.at), d.actor, d.operation, d.purpose,
              <Pill key="r" kind={d.allowed ? "ok" : "bad"}>{d.allowed ? t("ops.dash.pillAllowed") : t("ops.dash.pillDenied")}</Pill>, d.reason,
            ])} />
        </Card>

        <Card title={t("ops.compliance.auditLogTitle")} sub={t("ops.compliance.auditLogSub")}>
          <Table headers={[t("ops.dash.colHash"), t("ops.dash.colTimeUtc"), t("ops.dash.colWho"), t("ops.dash.colAction"), t("ops.dash.colResult"), t("ops.compliance.colObject"), t("ops.compliance.colFingerprint"), t("ops.compliance.colPrevious")]}
            empty={t("ops.dash.nothingAudited")}
            rows={data.events.map((e) => [
              e.seq, timeOf(e.at), e.actor, e.action, e.outcome + (e.reason ? ` / ${e.reason}` : ""),
              e.object.length > 28 ? `${e.object.slice(0, 28)}…` : e.object,
              <span key="h" className="mono">{e.hash}</span>, <span key="p" className="mono">{e.prev}</span>,
            ])} />
        </Card>
      </div>
    </>
  );
}
