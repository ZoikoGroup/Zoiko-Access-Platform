import { t, translated } from "@shared/i18n";
import { useEffect, useState } from "react";
import { getCompleteness, getPlatformForecast, type CompletenessData, type PlatformForecast } from "../api";
import { Card, Pill, Table } from "../ui";

const MISSING: Record<string, string> = translated({
  country: "plat.completeness.noCountryRecorded",
  signed_pack: "plat.completeness.noSignedCurrentPack",
  region: "plat.completeness.aSiteWithoutA",
  opening_hours: "plat.completeness.aSiteWithoutOpening",
  roles_outside_table: "plat.completeness.rolesThatDoNot",
});
const week = (iso: string) => new Date(`${iso}T00:00:00Z`).toLocaleDateString(undefined, { day: "numeric", month: "short" });

/** What each customer still has to set up (DEV-376), and appointments across every clinic (DEV-375). */
export function SetupAndForecast() {
  const [setup, setSetup] = useState<CompletenessData | null>(null);
  const [ahead, setAhead] = useState<PlatformForecast | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    getCompleteness().then(setSetup).catch((e) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
    getPlatformForecast().then(setAhead).catch(() => undefined);
  }, []);
  return (
    <div className="grid">
      <Card title={t("plat.completeness.customersToFinishSetting")} sub={setup ? t("plat.completeness.completeOfCustomerscountCustomers", { complete: setup.complete, customersCount: setup.customers.length }) : t("common.loading")}>
        {error && <div className="error" role="alert">{error}</div>}
        {setup && (
          <Table headers={[t("plat.aiPermits.customer"), t("clin.res.kind"), t("plat.settings.country"), t("plat.completeness.sites"), t("plat.completeness.stillToDo")]} empty={t("plat.completeness.noCustomerYet")}
            rows={setup.customers.map((c) => [
              c.name, c.type.replace(/_/g, " "), c.country || "-", String(c.sites),
              c.missing.length === 0 ? <Pill key="ok" kind="ok">complete</Pill>
                : <span key="m">{c.missing.map((m) => MISSING[m] ?? m).join("; ")}{c.roles_outside_table ? ` (${c.roles_outside_table})` : ""}</span>,
            ])} />
        )}
      </Card>
      {ahead && (
        <Card title={t("plat.completeness.appointmentsAcrossEveryClinic")} sub={t("plat.completeness.nextFourWeeksBooked", { method: ahead.method, waiting_now: ahead.waiting_now })}>
          <Table headers={[t("plat.completeness.weekOf"), t("ops.reports.colBookedSoFar"), t("plat.completeness.expectAbout")]} empty={t("plat.completeness.noWeeks")}
            rows={ahead.ahead.map((w) => [week(w.week), String(w.booked), String(w.expected)])} />
        </Card>
      )}
    </div>
  );
}
