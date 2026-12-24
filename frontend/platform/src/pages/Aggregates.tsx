import { useEffect, useState } from "react";
import { getAggregates, type AggregatesData } from "../api";
import { Card, Pill } from "../ui";

import { t } from "@shared/i18n";
// Safe totals (E-09, DEV-763): cross-customer counts by country; a small group is shown as hidden.

export function Aggregates() {
  const [data, setData] = useState<AggregatesData | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    getAggregates().then(setData).catch((e) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
  }, []);
  return (
    <>
      <div className="hero"><div>
        <h1>{t("plat.agg.title")}</h1>
        <p>{t("plat.agg.intro", { min: data?.minimum_group ?? 5 })}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {!data ? <p>{t("common.loading")}</p> : data.measures.map((m) => (
        <Card key={m.measure} title={t(`plat.agg.m_${m.measure}` as "plat.agg.m_customers")}>
          {m.groups.map((g) => (
            <div key={g.country} className="appt">
              <div className="info"><b>{g.country === "not set" ? t("plat.agg.notSet") : g.country}</b></div>
              {g.count === null ? <Pill kind="info">{t("plat.agg.hidden")}</Pill> : <b>{g.count}</b>}
            </div>
          ))}
          <div className="appt">
            <div className="info"><b>{t("plat.agg.total")}</b></div>
            {m.total === null ? <Pill kind="info">{t("plat.agg.withheld")}</Pill> : <b>{m.total}</b>}
          </div>
        </Card>
      ))}
    </>
  );
}
