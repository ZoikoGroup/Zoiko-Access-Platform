import { useEffect, useState } from "react";
import { getTelemetryFilter, type TelemetryFilterData } from "../api";
import { Card, Pill } from "../ui";

import { t } from "@shared/i18n";
// The telemetry export filter (A-03, DEV-754): what may leave the cell, and how many items were
// refused by kind. Never a value, a label name or a source.

const KIND_TEXT: Record<string, string> = {
  "label not on the list": "plat.telemetry.kind_label not on the list",
  "person or object identifier": "plat.telemetry.kind_person or object identifier",
  "email address": "plat.telemetry.kind_email address",
  "telephone number": "plat.telemetry.kind_telephone number",
  "NHS number": "plat.telemetry.kind_NHS number",
  "secret": "plat.telemetry.kind_secret",
  "free text": "plat.telemetry.kind_free text",
};

export function TelemetryFilter() {
  const [data, setData] = useState<TelemetryFilterData | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    getTelemetryFilter().then(setData).catch((e) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
  }, []);
  return (
    <>
      <div className="hero"><div>
        <h1>{t("plat.telemetry.title")}</h1>
        <p>{t("plat.telemetry.intro")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <Card title={t("plat.telemetry.refusedTitle")} sub={t("plat.telemetry.refusedSub")}>
        {!data ? <p>{t("common.loading")}</p> : data.refused_total === 0 ? <p>{t("plat.telemetry.noneRefused")}</p> : data.refused.filter((r) => r.count > 0).map((r) => (
          <div key={r.kind} className="appt">
            <div className="info"><b>{t(KIND_TEXT[r.kind] as "plat.telemetry.kind_secret")}</b></div>
            <Pill kind="bad">{t("plat.telemetry.count", { count: r.count })}</Pill>
          </div>
        ))}
      </Card>
      <Card title={t("plat.telemetry.allowedTitle")} sub={t("plat.telemetry.allowedSub")}>
        {!data ? <p>{t("common.loading")}</p> : <>
          <p>{data.allowed_labels.map((l) => <code key={l} style={{ marginRight: 8 }}>{l}</code>)}</p>
          <p>{t("plat.telemetry.limits", { chars: data.max_characters, words: data.max_words })}</p>
        </>}
      </Card>
    </>
  );
}
