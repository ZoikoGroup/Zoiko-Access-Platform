import { useEffect, useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { getContactNeeds, saveContactNeeds, type ContactNeedsView } from "./api";

/** How this patient needs to be contacted, and what helps (GHE-16 TC39). When an important update
 *  can't reach them digitally, or they chose another way, their clinic is asked to contact them. */
export function ContactNeedsCard({ person, editable }: { person: string; editable: boolean }) {
  const [view, setView] = useState<ContactNeedsView | null>(null);
  const [way, setWay] = useState("digital");
  const [needs, setNeeds] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const [language, setLanguage] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);

  useEffect(() => {
    let live = true;
    getContactNeeds(person)
      .then((v) => {
        if (!live) return;
        setView(v); setWay(v.contact.preferred_way); setNeeds(v.contact.needs); setNote(v.contact.note); setLanguage(v.contact.language ?? "");
      })
      .catch(() => { if (live) setError(t("contactNeeds.couldNotLoad")); });
    return () => { live = false; };
  }, [person]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(""); setDone(false);
    try { setView(await saveContactNeeds(person, { preferred_way: way, needs, note, language: interpreting ? language : "" })); setDone(true); }
    catch { setError(t("contactNeeds.couldNotSave")); }
    finally { setBusy(false); }
  }

  const interpreting = needs.includes("interpreter") || needs.includes("sign_language");
  if (!view) return error ? <div className="error" role="alert">{error}</div> : null;
  const toggle = (code: string) =>
    setNeeds(needs.includes(code) ? needs.filter((n) => n !== code) : [...needs, code]);
  return (
    <form className="profile-form" onSubmit={(e) => void submit(e)} style={{ marginTop: 16 }}>
      <h3>{t("contactNeeds.title")}</h3>
      <p className="muted">{t("contactNeeds.lead")}</p>
      <label>{t("contactNeeds.way")}
        <select value={way} onChange={(e) => setWay(e.target.value)} disabled={!editable}>
          {view.ways.map((w) => <option key={w} value={w}>{t(`contactNeeds.way.${w}` as MessageKey)}</option>)}
        </select>
      </label>
      <fieldset disabled={!editable}>
        <legend>{t("contactNeeds.needs")}</legend>
        {view.needs.map((n) => (
          <label key={n} className="check">
            <input type="checkbox" checked={needs.includes(n)} onChange={() => toggle(n)} />{" "}
            {t(`contactNeeds.need.${n}` as MessageKey)}
          </label>
        ))}
      </fieldset>
      {interpreting && (   /* DEV-867: which language the interpreter needs */
        <label>{t("contactNeeds.language")}
          <input value={language} maxLength={40} onChange={(e) => setLanguage(e.target.value)} disabled={!editable} />
        </label>
      )}
      <label>{t("contactNeeds.note")}
        <input value={note} maxLength={200} onChange={(e) => setNote(e.target.value)} disabled={!editable} />
      </label>
      {error && <div className="error" role="alert">{error}</div>}
      {done && <div className="success" role="status">{t("common.saved")}</div>}
      {editable && <div><button className="btn" type="submit" disabled={busy}>{t("contactNeeds.save")}</button></div>}
    </form>
  );
}
