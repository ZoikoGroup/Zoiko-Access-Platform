import { useEffect, useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { getCareTeam, type CareTeamPerson } from "../api";
import { Card, Pill } from "../ui";

// Keys only: the words are looked up when the screen is drawn, in the chosen language.
const WHY: Record<string, MessageKey> = {
  appointment: "careTeam.whyAppointment",
  care_team: "careTeam.whyCareTeam",
  referral: "careTeam.whyReferral",
};

export function CareTeam() {
  const [people, setPeople] = useState<CareTeamPerson[] | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    getCareTeam().then(setPeople).catch((e) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
  }, []);

  const team = people?.flatMap((p) => p.team) ?? [];
  return (
    <>
      <div className="hero"><div>
        <h1>{t("careTeam.title")}</h1>
        <p>{t("careTeam.lead")}</p>
      </div></div>
      {error && <div className="error">{error}</div>}
      <div className="grid">
        <Card title={t("careTeam.treatingNow", { count: team.length })}>
          {people === null ? <div className="empty">{t("common.loading")}</div> : team.length === 0 ? (
            <div className="empty">{t("careTeam.nobody")}</div>
          ) : team.map((m, i) => (
            <div className="appt" key={`${m.clinician}-${i}`}>
              <div className="info">
                <b>{m.clinician || t("careTeam.aDoctor")}</b>
                <small>{WHY[m.basis] ? t(WHY[m.basis]) : m.basis}</small>
                <small>{m.until
                  ? t("careTeam.sinceUntil", { since: m.since.slice(0, 10), until: m.until.slice(0, 10) })
                  : t("careTeam.since", { since: m.since.slice(0, 10) })}</small>
              </div>
              <Pill kind="ok">{t("careTeam.canSee")}</Pill>
            </div>
          ))}
        </Card>
      </div>
    </>
  );
}
