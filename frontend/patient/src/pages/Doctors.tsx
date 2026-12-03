import { useEffect, useState } from "react";
import { getDirectory, type Directory, type DirectoryDoctor } from "../api";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";

function when(local: string): string {
  return new Date(local).toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
}

function Listing({ d, onFind }: { d: DirectoryDoctor; onFind: (q: string) => void }) {
  const check = d.name_check;
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{d.name || t("docdir.aDoctor")}</b>{" "}
        {check.state === "verified"
          ? <Pill kind="ok">{t("docdir.nameChecked")}</Pill>
          : <Pill kind="info">{t("docdir.nameNotChecked")}</Pill>}
        <small>{d.organization.name} · {d.services.map((s) => s.name).join(", ")}</small>
        <small>{d.places.map((p) => [p.name, p.address].filter(Boolean).join(", ")).join(" · ")}</small>
        {check.state === "verified" && (
          <small>{t("docdir.nameCheckedOn", { date: check.checked_on, basis: check.basis })}</small>
        )}
        {d.qualifications.map((q) => (
          <small key={`${q.title}-${q.issuer}`}>
            <b>{q.title}</b>, {q.issuer}. {q.checked_on ? t("docdir.checkedByClinicOn", { date: q.checked_on }) : t("docdir.checkedByClinic")}
          </small>
        ))}
        <small>
          {d.next_free ? t("docdir.nextFree", { when: when(d.next_free.local_start), zone: d.next_free.zone, n: d.free_times }) : t("docdir.noFreeTimes")}
          {" "}{d.booking_method === "booking_system"
            ? t("docdir.systemConfirms")
            : t("docdir.clinicConfirms")}
        </small>
      </div>
      <div className="form-row">
        <button className="btn" onClick={() => onFind(d.services[0]?.name ?? d.name)}>{t("docdir.seeTimes")}</button>
      </div>
    </div>
  );
}

/** The provider directory: who you can book with, and what is known about each, with where it comes from. */
export function Doctors({ onFind }: { onFind: (q: string) => void }) {
  const [data, setData] = useState<Directory | null>(null);
  const [text, setText] = useState("");
  const [applied, setApplied] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    getDirectory(applied).then((d) => { setData(d); setError(""); })
      .catch((e) => setError(e instanceof Error ? e.message : t("docdir.couldNotLoad")));
  }, [applied]);
  return (
    <>
      <div className="hero"><div>
        <h1>{t("docdir.title")}</h1>
        <p>{t("docdir.intro")}</p>
      </div></div>
      {error && <div className="error" role="alert">{error}</div>}
      <form className="form-row" onSubmit={(e) => { e.preventDefault(); setApplied(text.trim()); }}>
        <input value={text} maxLength={100} placeholder={t("docdir.searchPh")} aria-label={t("docdir.searchLabel")}
          onChange={(e) => setText(e.target.value)} />{" "}
        <button className="btn" type="submit">{t("docdir.search")}</button>
      </form>
      <div className="grid">
        <Card title={data ? t(data.doctors.length === 1 ? "docdir.countOne" : "docdir.countMany", { n: data.doctors.length }) : t("docdir.doctors")}
          sub={data ? `${data.disclaimer} ${t("docdir.timesAsOf", { time: new Date(data.availability.as_of).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" }), source: data.availability.source })}` : ""}>
          {data === null ? <div className="empty">{t("common.loading")}</div> : data.doctors.length === 0
            ? <div className="empty">{t("docdir.noMatch")}</div>
            : data.doctors.map((d) => <Listing key={d.id} d={d} onFind={onFind} />)}
        </Card>
      </div>
    </>
  );
}
