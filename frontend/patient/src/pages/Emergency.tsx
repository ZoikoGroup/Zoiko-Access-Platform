import { useEffect, useState } from "react";
import { t, directionOf } from "@shared/i18n";
import { getEmergency, type Emergency } from "../api";

/** The clinic country's emergency number and, when an approved country pack carries it, emergency
 *  wording in one of this person's own languages (DEV-185, DEV-591). Nothing is translated here:
 *  without approved wording only the app's own words show. */
export function useEmergency(): Emergency {
  const [found, setFound] = useState<Emergency>({ number: null, text: null });
  useEffect(() => { getEmergency(navigator.languages ?? [navigator.language]).then(setFound).catch(() => undefined); }, []);
  return found;
}

export function ApprovedWording({ emergency }: { emergency: Emergency }) {
  const { text, number } = emergency;
  if (!text) return null;
  return (
    <div className="notice" lang={text.language} dir={directionOf(text.language)} style={{ textAlign: "start" }}>
      <b>{text.wording}</b>
      {number && <> <a href={`tel:${number.replace(/[^+0-9]/g, "")}`}><bdi dir="ltr">{number}</bdi></a></>}
    </div>
  );
}

/** Other approved numbers (AT47, DEV-654), shown only when the country pack lists them. The labels
 *  are the pack's own words, approved with it; nothing is added here. */
export function Alternatives({ items }: { items?: { label: string; number: string }[] }) {
  if (!items || items.length === 0) return null;
  return (
    <div>
      <p>{t("help.otherNumbers")}</p>
      <ul>
        {items.map((a) => (
          <li key={a.number}>{a.label}: <a href={`tel:${a.number.replace(/[^+0-9]/g, "")}`}><bdi dir="ltr">{a.number}</bdi></a></li>
        ))}
      </ul>
    </div>
  );
}

export function EmergencyNumber({ number }: { number: string | null }) {
  if (!number) return null;
  return <p>{t("help.yourNumber")} <a href={`tel:${number.replace(/[^+0-9]/g, "")}`}><bdi dir="ltr"><b>{number}</b></bdi></a>.</p>;
}
