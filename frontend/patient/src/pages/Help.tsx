import { useEffect, useState } from "react";
import { t } from "@shared/i18n";
import { getEmergencyNumber, type Booking } from "../api";
import { Card } from "../ui";
import type { PageId } from "../App";

interface Site {
  organization: string;
  name: string;
  address: string;
  phone: string;
}

/** The sites the patient has dealt with, once each, most recent first. */
export function sitesOf(bookings: Booking[]): Site[] {
  const seen = new Map<string, Site>();
  const recent = [...bookings].sort((a, b) => b.created_at.localeCompare(a.created_at));
  for (const b of recent) {
    if (!seen.has(b.location.id)) {
      seen.set(b.location.id, {
        organization: b.organization.name, name: b.location.name,
        address: b.location.address, phone: b.location.phone ?? "",
      });
    }
  }
  return [...seen.values()];
}

export function Help({ bookings, goTo }: { bookings: Booking[]; goTo: (page: PageId) => void }) {
  // Shown only when an approved country pack for the clinic's country states one. Otherwise nothing is added.
  const [emergency, setEmergency] = useState<string | null>(null);
  useEffect(() => { getEmergencyNumber().then(setEmergency).catch(() => setEmergency(null)); }, []);
  const sites = sitesOf(bookings);
  return (
    <>
      <div className="hero"><div>
        <h1>{t("help.title")}</h1>
        <p>{t("help.lead")}</p>
      </div></div>
      <div className="grid">
        <Card title={t("help.emergencyTitle")}>
          <p><b>{t("help.notEmergency")}</b> {t("help.callNow")}</p>
          {emergency && <p>{t("help.yourNumber")} <a href={`tel:${emergency.replace(/[^+0-9]/g, "")}`}><b>{emergency}</b></a>.</p>}
        </Card>
        <Card title={t("help.clinicsTitle")} sub={t("help.clinicsSub")}>
          {sites.length === 0 ? (
            <div className="empty">{t("help.noClinics")} <button className="link" onClick={() => goTo("find")}>{t("help.findHealthcare")}</button></div>
          ) : sites.map((s) => (
            <div className="appt" key={`${s.organization}-${s.name}`}>
              <div className="info">
                <b>{s.organization}</b>
                <small>{s.name}{s.address ? `, ${s.address}` : ""}</small>
                <small>{s.phone ? <>{t("help.phone")} <a href={`tel:${s.phone.replace(/[^+0-9]/g, "")}`}>{s.phone}</a></> : t("help.noPhone")}</small>
              </div>
              <button className="btn ghost" onClick={() => goTo("messages")}>{t("help.sendMessage")}</button>
            </div>
          ))}
        </Card>
      </div>
    </>
  );
}
