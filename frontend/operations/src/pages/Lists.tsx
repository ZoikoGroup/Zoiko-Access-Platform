import { useState } from "react";
import { t } from "@shared/i18n";
import { getDirectory, getPatients } from "../api";
import { Gate, useLoad } from "../useLoad";
import { Card, Patient, Pill, Table } from "../ui";
import { PatientDeath } from "./PatientDeath";
import { PatientCoverage } from "./PatientCoverage";
import { PatientDetails } from "./PatientDetails";
import { PatientIdentity } from "./PatientIdentity";

export function Patients({ initialSearch = "" }: { initialSearch?: string }) {
  const [version, setVersion] = useState(0);        // a new number reloads the list
  const [editing, setEditing] = useState("");
  const [search, setSearch] = useState(initialSearch);
  const result = useLoad(getPatients, 10_000, version);
  return (
    <Gate result={result}>
      {(all) => {
        const word = search.trim().toLowerCase();
        const patients = word
          ? all.filter((p) => (p.patient_name ?? "").toLowerCase().includes(word) || p.id.toLowerCase().startsWith(word))
          : all;
        return (
        <>
          <div className="hero"><div>
            <h1>{t("ops.nav.patients")}</h1>
            <p>{t("ops.lists.patientsLead")}</p>
          </div>
          <span className="spacer" />
          <input aria-label={t("ops.lists.searchAria")} placeholder={t("ops.lists.searchPlaceholder")} value={search}
            onChange={(e) => setSearch(e.target.value)}
            style={{ padding: "9px 12px", border: "1px solid var(--line)", borderRadius: 10, background: "var(--bg)", minWidth: 220 }} />
          </div>
          <div className="grid">
            <Card title={word ? t("ops.lists.patientsOf", { filtered: patients.length, total: all.length }) : t(all.length === 1 ? "ops.lists.patientCountOne" : "ops.lists.patientCountMany", { count: all.length })}>
              <Table headers={[t("ops.lists.colPatient"), t("ops.lists.colStatus"), t("ops.lists.colOwnLogin"), t("ops.lists.colClinicians"), t("ops.lists.colGuardians"), t("ops.lists.colDetails")]}
                empty={word ? t("ops.lists.emptySearch") : t("ops.lists.emptyPatients")}
                rows={patients.map((p) => [
                  <Patient key="i" name={p.patient_name} id={p.id} />,
                  <Pill key="s" kind={p.status === "active" ? "ok" : "bad"}>{p.status}</Pill>,
                  <span key="v">
                    <Pill kind={p.identity_status === "verified" ? "ok" : "warn"}>{p.identity_status === "verified" ? t("ops.lists.verified") : t("ops.lists.notVerified")}</Pill>
                    {p.under_review && <><br /><Pill kind="bad">{t("ops.lists.possibleDuplicate")}</Pill></>}
                    {p.same_as_another && <><br /><Pill kind="info">{t("ops.lists.sameAsAnother")}</Pill></>}
                  </span>,
                  p.has_login ? t("ops.lists.yes") : <Pill key="n" kind="warn">{t("ops.lists.noLogin")}</Pill>,
                  p.care.filter((c) => c.status === "active" && !c.contested).map((c) => c.clinician).join(", ") || t("ops.lists.none"),
                  p.proxies.filter((g) => g.status === "active").map((g) => t("ops.lists.guardianProxy", { guardian: g.guardian, type: g.type })).join(", ") || t("ops.lists.none"),
                  <button key="d" className="btn ghost" onClick={() => setEditing(p.id)}>
                    {p.patient_name ? t("ops.lists.edit") : t("ops.lists.addDetails")}
                  </button>,
                ])} />
            </Card>
          </div>
          {editing && (
            <div className="grid">
              <PatientDetails person={editing} onClose={() => setEditing("")}
                onSaved={() => { setEditing(""); setVersion((v) => v + 1); }} />
              <PatientIdentity person={editing} onChanged={() => setVersion((v) => v + 1)} />
              <PatientCoverage person={editing} />
              <PatientDeath person={editing} onChanged={() => setVersion((v) => v + 1)} />
            </div>
          )}
        </>
        );
      }}
    </Gate>
  );
}

export function Organizations() {
  const result = useLoad(getDirectory);
  return (
    <Gate result={result}>
      {(dir) => {
        const staffAt = (orgId: string) =>
          dir.staff.flatMap((m) =>
            m.roles.filter((r) => r.organization_id === orgId && r.status === "active").map((r) => `${m.login} (${r.role})`));
        return (
          <>
            <div className="hero"><div>
              <h1>{t("ops.nav.organizations")}</h1>
              <p>{t("ops.lists.orgsLead")}</p>
            </div></div>
            <div className="grid">
              <Card title={t(dir.organizations.length === 1 ? "ops.lists.orgCountOne" : "ops.lists.orgCountMany", { count: dir.organizations.length })}>
                <Table headers={[t("ops.lists.colOrganization"), t("ops.lists.colStatus"), t("ops.lists.colStaffAndRoles")]} empty={t("ops.lists.emptyOrgs")}
                  rows={dir.organizations.map((o) => [
                    o.name,
                    <Pill key="s" kind={o.status === "active" ? "ok" : "bad"}>{o.status}</Pill>,
                    staffAt(o.id).join(", ") || t("ops.lists.nobodyYet"),
                  ])} />
              </Card>
              <Card title={t(dir.staff.length === 1 ? "ops.lists.staffLoginOne" : "ops.lists.staffLoginMany", { count: dir.staff.length })}>
                <Table headers={[t("ops.lists.colLogin"), t("ops.lists.colType"), t("ops.lists.colStatus"), t("ops.lists.colRoles")]} empty={t("ops.lists.emptyStaff")}
                  rows={dir.staff.map((m) => [
                    m.login, m.type, <Pill key="s" kind={m.status === "active" ? "ok" : "bad"}>{m.status}</Pill>,
                    m.roles.filter((r) => r.status === "active").map((r) => t("ops.lists.roleAtOrg", { role: r.role, org: r.organization_name })).join(", ") || t("ops.lists.none"),
                  ])} />
              </Card>
            </div>
          </>
        );
      }}
    </Gate>
  );
}
