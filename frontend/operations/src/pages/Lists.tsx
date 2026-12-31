import { useEffect, useState } from "react";
import { t } from "@shared/i18n";
import { getDirectory, getPatientsPage } from "../api";
import { OlderButton, usePagedLoad } from "@shared/paging";
import { Gate, useLoad } from "../useLoad";
import { Card, Patient, Pill, Table } from "../ui";
import { PatientDeath } from "./PatientDeath";
import type { ListFilter } from "../api";
import { FilterBar } from "../FilterBar";
import { saveCsv } from "../listCsv";
import type { PatientRow } from "../types";
import { PatientContact } from "./PatientContact";
import { PatientCoverage } from "./PatientCoverage";
import { PatientDetails } from "./PatientDetails";
import { PatientIdentity } from "./PatientIdentity";
import { ContactNeedsList } from "./ContactNeedsList";

/** The rows shown, as a spreadsheet. */
function downloadPatients(rows: PatientRow[]) {
  saveCsv("zoiko-patients",
    ["Patient", "Patient reference", "Status", "Identity", "Own login", "Clinicians", "Guardians"],
    rows.map((p) => [
      p.patient_name ?? "", p.id, p.status, p.identity_status, p.has_login ? "yes" : "no",
      p.care.filter((c) => c.status === "active" && !c.contested).map((c) => c.clinician).join("; "),
      p.proxies.filter((g) => g.status === "active").map((g) => `${g.guardian} (${g.type})`).join("; "),
    ]));
}

export function Patients({ initialSearch = "" }: { initialSearch?: string }) {
  const [version, setVersion] = useState(0);        // a new number reloads the list
  const [editing, setEditing] = useState("");
  const [search, setSearch] = useState(initialSearch);
  const [filter, setFilter] = useState<ListFilter>({});
  // Three letters or more are searched on the server, across every patient, a moment after typing stops.
  const [serverQ, setServerQ] = useState(initialSearch.trim().length >= 3 ? initialSearch.trim() : "");
  useEffect(() => {
    const wanted = search.trim().length >= 3 ? search.trim() : "";
    const timer = setTimeout(() => setServerQ(wanted), 350);
    return () => clearTimeout(timer);
  }, [search]);
  const first = useLoad(() => getPatientsPage(null, serverQ), 10_000, version);
  const paged = usePagedLoad(first, (cursor) => getPatientsPage(cursor, serverQ), (p) => p.patients, (p) => p.id, serverQ);
  const result = paged.result;
  return (
    <Gate result={result}>
      {(all) => {
        const word = search.trim().toLowerCase();
        const named = word && !serverQ                 // the server has already matched a longer search
          ? all.filter((p) => (p.patient_name ?? "").toLowerCase().includes(word) || p.id.toLowerCase().startsWith(word))
          : all;
        const patients = named.filter((p) =>
          (!filter.status || p.status === filter.status)
          && (!filter.identity || (p.identity_status === "verified") === (filter.identity === "verified"))
          && (!filter.login || p.has_login === (filter.login === "yes")));
        const narrowed = Boolean(word) || Object.values(filter).some(Boolean);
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
            <Card title={narrowed ? `${patients.length} of ${all.length} patients` : `${all.length}${paged.hasMore ? "+" : ""} patient${all.length === 1 && !paged.hasMore ? "" : "s"}`}>
              <FilterBar label={t("ops.find.patientsLabel")} dates={false} applied={filter} onSearch={setFilter} downloading={false}
                onDownload={() => downloadPatients(patients)}
                choices={[
                  { key: "status", label: t("ops.find.recordStatus"), any: t("ops.find.allStatuses"), options: [...new Set(all.map((p) => p.status))].sort().map((s) => ({ value: s, label: s })) },
                  { key: "identity", label: t("ops.find.identity"), any: t("ops.find.any"), options: [{ value: "verified", label: t("ops.lists.verified") }, { value: "not", label: t("ops.lists.notVerified") }] },
                  { key: "login", label: t("ops.find.ownLogin"), any: t("ops.find.any"), options: [{ value: "yes", label: t("ops.lists.yes") }, { value: "no", label: t("ops.lists.noLogin") }] },
                ]} />
              <Table headers={["Patient", "Status", "Identity", "Own login", "Clinicians with a care relationship", "Guardians with a proxy", "Details"]}
                empty={narrowed ? t("ops.find.noPatient") : t("ops.lists.noPatients")}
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
              <OlderButton hasMore={paged.hasMore} busy={paged.busy} error={paged.error} label={t("ops.lists.showMorePatients")} onMore={paged.more} />
              {paged.hasMore && (Object.values(filter).some(Boolean) || (Boolean(word) && !serverQ)) && <p className="muted" role="status">{t("ops.lists.loadedOnly", { count: all.length })}</p>}
            </Card>
          </div>
          {editing && (
            <div className="grid">
              <PatientDetails person={editing} onClose={() => setEditing("")}
                onSaved={() => { setEditing(""); setVersion((v) => v + 1); }} />
              <PatientIdentity person={editing} onChanged={() => setVersion((v) => v + 1)} />
              <PatientCoverage person={editing} />
              <PatientDeath person={editing} onChanged={() => setVersion((v) => v + 1)} />
              <PatientContact person={editing} />
            </div>
          )}
          <div className="grid">
            <ContactNeedsList onOpen={setEditing} />
          </div>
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
