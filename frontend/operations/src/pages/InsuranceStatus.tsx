import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { getInsuranceStatus } from "../api";
import type { CoverState, InsuranceStatusData, InsurancePatient } from "../consoleTypes";
import { Gate, useLoad } from "../useLoad";
import { Card, Patient, Pill, StatCard, Table, type PillKind } from "../ui";

const STATE: Record<CoverState, { textKey: MessageKey; kind: PillKind }> = {
  covered: { textKey: "ops.insurance.stateCovered", kind: "ok" },
  ending_soon: { textKey: "ops.insurance.stateEndingSoon", kind: "warn" },
  none_in_force: { textKey: "ops.insurance.stateNoneInForce", kind: "bad" },
  not_shared: { textKey: "ops.insurance.stateNotShared", kind: "info" },
};

const day = (iso: string | null) => (iso ? new Date(`${iso}T00:00:00`).toLocaleDateString() : t("ops.insurance.noEndDate"));

/** What this clinic can say about its patients' insurance, and who to ask before a visit (DEV-368,
 * ported from the maruthi branch's Billing & Claims overview). */
export function InsuranceStatus() {
  const result = useLoad(getInsuranceStatus, 30_000);
  return <Gate result={result}>{(d) => <View data={d} />}</Gate>;
}

function View({ data }: { data: InsuranceStatusData }) {
  const c = data.counts;
  const rows = (list: InsurancePatient[]) => list.map((p) => [
    <Patient key="p" name={p.patient_name} id={p.id} />,
    <Pill key="s" kind={STATE[p.state].kind}>{t(STATE[p.state].textKey)}</Pill>,
    p.state === "not_shared" ? t("ops.insurance.notSharedWithStaff") : p.insurer ? `${p.insurer}${p.plan ? `, ${p.plan}` : ""}` : t("ops.insurance.none"),
    p.state === "covered" || p.state === "ending_soon" ? day(p.valid_until) : "",
    p.upcoming_visit ? t("ops.insurance.yes") : t("ops.insurance.no"),
  ]);
  const headers = [t("ops.lists.colPatient"), t("ops.insurance.colInsurance"), t("ops.insurance.colInsurerAndPlan"), t("ops.insurance.colValidUntil"), t("ops.insurance.colVisitComing")];
  return (
    <>
      <div className="hero"><div>
        <h1>{t("ops.nav.insurance")}</h1>
        <p>{t("ops.insurance.lead")}</p>
      </div></div>
      <div className="grid stats">
        <StatCard icon="patients" label={t("ops.nav.patients")} value={c.patients} note={t("ops.insurance.statAtClinic")} />
        <StatCard icon="shield" label={t("ops.insurance.stateCovered")} value={c.covered} note={t("ops.insurance.statSharedInForce")} />
        <StatCard icon="bolt" label={t("ops.insurance.stateEndingSoon")} value={c.ending_soon} note={t("ops.insurance.statEndingNote", { days: data.ending_soon_days })} />
        <StatCard icon="link" label={t("ops.insurance.stateNoneInForce")} value={c.none_in_force} note={t("ops.insurance.statNoneNote")} />
        <StatCard icon="providers" label={t("ops.insurance.notShared")} value={c.not_shared} note={t("ops.insurance.statPatientDecides")} />
      </div>
      <div className="grid">
        <Card title={t("ops.insurance.askBeforeVisit", { count: c.needs_attention })}
          sub={t("ops.insurance.askBeforeVisitSub")}>
          <Table headers={headers} empty={t("ops.insurance.askBeforeVisitEmpty")} rows={rows(data.attention)} />
        </Card>
        <Card title={t("ops.insurance.allPatients", { count: c.patients })}>
          <Table headers={headers} empty={t("ops.lists.emptyPatients")} rows={rows(data.patients)} />
        </Card>
      </div>
    </>
  );
}
