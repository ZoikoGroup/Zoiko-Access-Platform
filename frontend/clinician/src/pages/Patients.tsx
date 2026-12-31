import { useState } from "react";
import { getPatients } from "../api";
import { Gate, useLoad } from "../useLoad";
import { Card, Patient, Pill, Table } from "../ui";
import { ConditionFlags } from "./ConditionFlags";
import { RecordReferences } from "./RecordReferences";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const WHY: Record<string, MessageKey> = {
  appointment: "clin.whyAppointment", referral: "clin.whyReferral", care_team: "clin.whyCareTeam",
};

export function Patients({ initialSearch = "" }: { initialSearch?: string }) {
  const [search, setSearch] = useState(initialSearch);
  const result = useLoad(getPatients);
  const [records, setRecords] = useState<{ id: string; name: string } | null>(null);
  const [flags, setFlags] = useState<{ id: string; name: string } | null>(null);
  return (
    <Gate result={result}>
      {(all) => {
        const word = search.trim().toLowerCase();
        const rows = word
          ? all.filter((p) => (p.patient_name ?? "").toLowerCase().includes(word) || p.id.toLowerCase().startsWith(word))
          : all;
        return (
        <>
          <div className="hero"><div>
            <h1>{t("clin.nav.patients")}</h1>
            <p>{t("clin.patientsLead")}</p>
          </div>
          <span className="spacer" />
          <input aria-label={t("clin.searchPatients")} placeholder={t("clin.searchByName")} value={search}
            onChange={(e) => setSearch(e.target.value)}
            style={{ padding: "9px 12px", border: "1px solid var(--line)", borderRadius: 10, background: "var(--bg)", minWidth: 220 }} />
          </div>
          <div className="grid">
            <Card title={word ? t("clin.patientsOf", { n: rows.length, all: all.length }) : t(all.length === 1 ? "clin.patientOne" : "clin.patientsMany", { n: all.length })}>
              <Table headers={[t("clin.colPatient"), t("clin.colWhy"), t("clin.colSince"), t("clin.colAppointments"), t("clin.colRecords"), t("clin.cond.col")]}
                empty={word ? t("clin.noMatch") : t("clin.noPatients")}
                rows={rows.map((p) => [
                  <Patient key="i" name={p.patient_name} id={p.id} />,
                  <Pill key="b" kind="info">{WHY[p.basis] ? t(WHY[p.basis]) : p.basis}</Pill>,
                  p.since.slice(0, 10), p.appointments,
                  <button key="r" className="btn ghost" onClick={() => setRecords({ id: p.id, name: p.patient_name || p.id })}>
                    {t("clin.heldElsewhere")}<span className="sr-only"> {t("clin.heldElsewhereFor", { name: p.patient_name || p.id })}</span>
                  </button>,
                  <button key="c" className="btn ghost" onClick={() => setFlags({ id: p.id, name: p.patient_name || p.id })}>
                    {t("clin.cond.open")}<span className="sr-only"> {t("clin.heldElsewhereFor", { name: p.patient_name || p.id })}</span>
                  </button>,
                ])} />
            </Card>
            {flags && <ConditionFlags key={flags.id} person={flags.id} name={flags.name} onClose={() => setFlags(null)} />}
            {records && <RecordReferences key={records.id} person={records.id} name={records.name} onClose={() => setRecords(null)} />}
          </div>
        </>
        );
      }}
    </Gate>
  );
}
