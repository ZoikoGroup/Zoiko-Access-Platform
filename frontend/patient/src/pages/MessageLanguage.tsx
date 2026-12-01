import { useEffect, useState } from "react";
import { getMessageLanguage, setMessageLanguage, type MessageLanguage as Choice } from "../api";
import { Card } from "../ui";

/** The language of your own emails and texts (DEV-410). Only languages messages can be sent in
 *  are offered; until a translation of a message is approved, it comes in English. */
export function MessageLanguage() {
  const [available, setAvailable] = useState<Choice[]>([]);
  const [chosen, setChosen] = useState("");
  const [saved, setSaved] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    getMessageLanguage().then((r) => { setAvailable(r.available); setChosen(r.language || "en"); })
      .catch(() => setAvailable([]));
  }, []);
  if (available.length === 0) return null;
  return (
    <Card title="Language for emails and texts">
      {available.length === 1
        ? <p style={{ marginTop: 0 }}>Messages are sent in {available[0].name}. More languages will be offered here once their wording has been checked and approved.</p>
        : (
          <span style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
            <select aria-label="Language for emails and texts" value={chosen} onChange={(e) => { setChosen(e.target.value); setSaved(""); }}>
              {available.map((l) => <option key={l.code} value={l.code}>{l.name}</option>)}
            </select>
            <button className="btn" onClick={() => {
              setError("");
              setMessageLanguage(chosen).then(() => setSaved("Saved.")).catch((e: Error) => setError(e.message));
            }}>Save</button>
            {saved && <small role="status">{saved}</small>}
            {error && <small role="alert" style={{ color: "var(--bad)" }}>{error}</small>}
          </span>
        )}
    </Card>
  );
}
