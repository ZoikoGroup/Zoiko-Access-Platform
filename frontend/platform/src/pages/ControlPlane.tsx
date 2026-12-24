import { useEffect, useState } from "react";
import { getControlPlane, type ControlPlaneState } from "../api";
import { Card, Pill } from "../ui";

import { t } from "@shared/i18n";
// Control plane contact (AT-18, DEV-757): whether this cell is adding nothing new because the
// global control plane cannot be reached, and what that stops and does not stop.

export function ControlPlane() {
  const [data, setData] = useState<ControlPlaneState | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    getControlPlane().then(setData).catch((e) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
  }, []);
  return (
    <>
      <div className="hero"><div>
        <h1>{t("plat.cp.title")}</h1>
        <p>{t("plat.cp.intro")}</p>
        {data && <p><Pill kind={data.lost ? "bad" : "ok"}>{data.lost ? t("plat.cp.lost") : t("plat.cp.normal")}</Pill></p>}
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <Card title={t("plat.cp.refusedTitle")} sub={t("plat.cp.refusedSub")}>
        {!data ? <p>{t("common.loading")}</p> : data.refused.length === 0 ? <p>{t("plat.cp.noneRefused")}</p> : data.refused.map((r) => (
          <div key={r.kind} className="appt"><div className="info"><b>{t(`plat.cp.refused_${r.kind}` as "plat.cp.refused_role_grant")}</b></div></div>
        ))}
      </Card>
      <Card title={t("plat.cp.okTitle")}>
        {!data ? <p>{t("common.loading")}</p> : data.still_works.map((_, i) => <p key={i}>{t(`plat.cp.ok_${i}` as "plat.cp.ok_0")}</p>)}
      </Card>
    </>
  );
}
