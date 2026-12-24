import { useState } from "react";
import { AVAILABLE, directionOf, language, setLanguage, t } from "./i18n";

/** The on-screen language choice (GHE-16 TC35, DEV-873). It is remembered in this browser only.
 *  Each language is named in its own words and script. Choosing one reloads the page so every
 *  screen is drawn again in that language and direction. While only English is approved (DEV-402)
 *  the list has one entry and says so. */
export function LanguagePicker({ compact = false }: { compact?: boolean }) {
  const [code, setCode] = useState<string>(language());
  const single = AVAILABLE.length < 2;
  return (
    <label className={compact ? "lang-pick compact" : "lang-pick"}>
      <span>{t("sh.lang.label")}</span>
      <select value={code} disabled={single} aria-describedby={single && !compact ? "lang-only" : undefined}
        onChange={(e) => {
          const chosen = setLanguage(e.target.value);
          setCode(chosen);
          window.location.reload();
        }}>
        {AVAILABLE.map((l) => (
          <option key={l.code} value={l.code} lang={l.code} dir={directionOf(l.code)}>{l.name}</option>
        ))}
      </select>
      {single && !compact && <small id="lang-only">{t("sh.lang.onlyEnglish")}</small>}
    </label>
  );
}
