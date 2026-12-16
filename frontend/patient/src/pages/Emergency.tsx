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

export function EmergencyNumber({ number }: { number: string | null }) {
  if (!number) return null;
  return <p>{t("help.yourNumber")} <a href={`tel:${number.replace(/[^+0-9]/g, "")}`}><bdi dir="ltr"><b>{number}</b></bdi></a>.</p>;
}

/** Who else to call when that number cannot be reached (DEV-606), as the approved pack lists them. */
export function EmergencyAlternatives({ emergency }: { emergency: Emergency }) {
  const others = emergency.alternatives ?? [];
  if (others.length === 0) return null;
  return (
    <>
      <p style={{ marginBottom: 4 }}><b>{t("help.cannotGetThrough")}</b></p>
      <ul style={{ marginTop: 0, overflowWrap: "anywhere" }}>
        {others.map((one) => (
          <li key={one.phone}><bdi>{one.name}</bdi>: <a href={`tel:${one.phone.replace(/[^+0-9]/g, "")}`}><bdi dir="ltr">{one.phone}</bdi></a></li>
        ))}
      </ul>
    </>
  );
}
