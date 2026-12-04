import { useEffect, useState } from "react";
import { getResponsibilities, type Responsibilities as Data } from "../api";
import { Card, Pill } from "../ui";

import { t } from "@shared/i18n";
// Who is responsible for what (DEV-419). Two levels, never mixed: Zoiko itself (named once, for
// the whole platform) and each hospital (set up by that hospital in its own staff console).

const list = (names: string[]) => (names.length ? names.join(", ") : t("ops.lists.nobodyYet"));

export function Responsibilities() {
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    getResponsibilities().then(setData).catch((e) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
  }, []);
  return (
    <>
      <div className="hero"><div>
        <h1>{t("plat.responsibilities.whoDoesWhat")}</h1>
        <p>{t("plat.responsibilities.twoLevels")} <b>Zoiko</b> {t("plat.responsibilities.namesAFewPeople")} <b>{t("plat.responsibilities.eachHospital")}</b> {t("plat.responsibilities.setsUpItsOwn")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      {!data ? (!error && <div className="empty">{t("common.loading")}</div>) : (
        <div className="grid">
          <Card title={t("plat.responsibilities.zoikoOnceForThe")} sub={t("plat.responsibilities.namedAndConfirmedOn")}>
            <div className="info" style={{ display: "grid", gap: 4 }}>
              <small>{t("plat.responsibilities.masterKeyRecoveryCopies")} <b>{data.zoiko.key_holders.length} of {data.zoiko.key_holders_needed}</b> ({list(data.zoiko.key_holders)})</small>
              <small>{t("plat.responsibilities.signsProductionReleasesCto")} <b>{list(data.zoiko.cto)}</b>{t("plat.responsibilities.clinicalSafetyLead")} <b>{list(data.zoiko.clinical_safety_lead)}</b></small>
              <small>{t("plat.responsibilities.supportOfficers")} <b>{data.zoiko.support_officers}</b> {t("plat.responsibilities.safetyOfficers")} <b>{data.zoiko.safety_officers}</b>{data.zoiko.waiting_to_confirm > 0 ? t("plat.responsibilities.waitingToConfirmNamed", { waiting_to_confirm: data.zoiko.waiting_to_confirm }) : ""}</small>
            </div>
            {data.zoiko.gaps.length === 0
              ? <p><Pill kind="ok">{t("plat.responsibilities.complete")}</Pill></p>
              : <ul style={{ margin: "8px 0 0" }}>{data.zoiko.gaps.map((g) => <li key={g}><Pill kind="warn">gap</Pill> {g}</li>)}</ul>}
          </Card>
          <Card title={t("plat.responsibilities.hospitalsHospitalscount", { hospitalsCount: data.hospitals.length })} sub={t("plat.responsibilities.eachOneSetUp")}>
            {data.hospitals.length === 0 && <div className="empty">{t("plat.responsibilities.noHospitalYet")}</div>}
            {data.hospitals.map((h) => (
              <div key={h.id} className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
                <div className="info">
                  <b>{h.name} {h.status !== "active" && <Pill kind="warn">{h.status}</Pill>} {h.gaps.length === 0 ? <Pill kind="ok">{t("plat.responsibilities.complete")}</Pill> : <Pill kind="warn">{t(h.gaps.length === 1 ? "plat.responsibilities.gapsOne" : "plat.responsibilities.gapsMany", { count: h.gaps.length })}</Pill>}</b>
                  <small>{t("plat.responsibilities.administrators")} <b>{h.administrators}</b> {t("plat.responsibilities.receptionists")} <b>{h.receptionists}</b> {t("plat.responsibilities.doctors")} <b>{h.doctors}</b> {t("plat.responsibilities.sites")} <b>{h.sites}</b></small>
                  <small>Journeys in use: {h.journeys.length ? h.journeys.join(", ") : "none"} · two-step: {h.two_step_required ? "required" : t("plat.responsibilities.notRequired")} ({h.staff_with_two_step} of {h.staff} staff use it)</small>
                  {h.gaps.map((g) => <small key={g} style={{ color: "var(--warn, #9a6700)" }}>• {g}</small>)}
                </div>
              </div>
            ))}
          </Card>
        </div>
      )}
    </>
  );
}
