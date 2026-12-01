import { useState } from "react";
import { addService, askForListing, getOverview, getServices } from "../api";
import type { PartnerService } from "../types";
import { Card, Pill } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { Gate, useLoad } from "../useLoad";

const LISTING_TEXT: Record<string, MessageKey> = {
  draft: "part.svc.notListed", evidence_pending: "part.home.waitingReview", reviewed: "part.svc.reviewed",
  published: "part.svc.listed", suspended: "part.prog.withdrawnLabel",
};

function AddService({ organization, onDone }: { organization: string; onDone: () => void }) {
  const [name, setName] = useState("");
  const [category, setCategory] = useState("");
  const [minutes, setMinutes] = useState("30");
  const [mode, setMode] = useState("in_person");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError("");
    try {
      await addService({ organization, name, category, duration_minutes: Number(minutes), mode, description });
      setName(""); setCategory(""); setDescription("");
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err.message : t("part.svc.couldNotAdd"));
    } finally { setBusy(false); }
  }

  return (
    <form className="ref-form" onSubmit={(e) => void submit(e)}>
      <label>{t("part.svc.name")}<input className="field" value={name} onChange={(e) => setName(e.target.value)} required maxLength={120} /></label>
      <label>{t("part.svc.category")}<input className="field" value={category} onChange={(e) => setCategory(e.target.value)} required maxLength={60} /></label>
      <label>{t("part.svc.minutes")}<input className="field" type="number" min={5} max={480} value={minutes} onChange={(e) => setMinutes(e.target.value)} required /></label>
      <label>{t("part.svc.how")}
        <select value={mode} onChange={(e) => setMode(e.target.value)}>
          <option value="in_person">{t("appts.inPerson")}</option>
          <option value="video">{t("part.svc.byVideo")}</option>
        </select>
      </label>
      <label>{t("part.svc.what")}<textarea value={description} onChange={(e) => setDescription(e.target.value)} maxLength={500} /></label>
      {error && <div className="error" role="alert">{error}</div>}
      <button className="btn" type="submit" disabled={busy || !name || !category}>{busy ? t("part.adding") : t("part.svc.add")}</button>
    </form>
  );
}

function Row({ s, onChanged }: { s: PartnerService; onChanged: () => void }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function ask() {
    setBusy(true); setError("");
    try { await askForListing(s.id, note); setNote(""); onChanged(); }
    catch (err) { setError(err instanceof Error ? err.message : t("part.svc.couldNotAsk")); }
    finally { setBusy(false); }
  }
  return (
    <div className="appt" style={{ flexDirection: "column", alignItems: "stretch" }}>
      <div className="info">
        <b>{s.name} <Pill kind={s.listing_state === "published" ? "ok" : "info"}>{LISTING_TEXT[s.listing_state] ? t(LISTING_TEXT[s.listing_state]) : s.listing_state}</Pill></b>
        <small>{t("part.svc.meta", { category: s.category, min: s.duration_minutes, mode: s.mode === "video" ? t("part.svc.byVideoLower") : t("part.svc.inPersonLower") })}</small>
        {s.listing?.evidence_note && <small>{t("part.svc.evidenceGiven", { note: s.listing.evidence_note })}</small>}
      </div>
      {s.listing_state === "draft" && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <input className="field" aria-label={t("part.svc.evidenceFor", { name: s.name })} placeholder={t("part.svc.evidencePh")}
            value={note} onChange={(e) => setNote(e.target.value)} style={{ flex: 1, minWidth: 220 }} />
          <button className="btn" disabled={busy || note.trim().length < 3} onClick={() => void ask()}>{t("part.svc.ask")}</button>
        </div>
      )}
      {error && <div className="error" role="alert">{error}</div>}
    </div>
  );
}

export function Services() {
  const [n, setN] = useState(0);              // changing the key loads everything again
  return <ServicesInner key={n} onChanged={() => setN(n + 1)} />;
}

function ServicesInner({ onChanged }: { onChanged: () => void }) {
  const overview = useLoad(getOverview, 120_000);
  const list = useLoad(getServices, 30_000);
  const organization = overview.data?.roles[0]?.organization.id ?? "";
  return (
    <>
      <div className="hero"><div>
        <h1>{t("part.nav.services")}</h1>
        <p>{t("part.svc.lead")}</p>
      </div></div>
      <div className="grid">
        <Card title={t("part.svc.yours")}>
          <Gate result={list}>
            {(rows) => rows.length === 0
              ? <div className="empty">{t("part.svc.none")}</div>
              : rows.map((s) => <Row key={s.id} s={s} onChanged={onChanged} />)}
          </Gate>
        </Card>
        <Card title={t("part.svc.addTitle")}>
          {organization
            ? <AddService organization={organization} onDone={onChanged} />
            : <div className="empty">{t("part.svc.loadingOrg")}</div>}
        </Card>
      </div>
    </>
  );
}
