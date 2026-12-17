/**
 * GHE-16 TC38 (DEV-682): shown once when the tab opened at an address that names no page in this
 * app (an old bookmark, a mistyped or out-of-date link). The home page opens instead; this says
 * why, and goes away when dismissed. An address grants nothing either way: the server checks every
 * request.
 */
import { useState } from "react";
import { t } from "./i18n";
import { forgetUnknownAddress, openedWithUnknownAddress } from "./paths";

export function LostLinkNotice() {
  const [shown, setShown] = useState(openedWithUnknownAddress);
  if (!shown) return null;
  return (
    <div className="notice" role="status">
      {t("common.unknownAddress")}{" "}
      <button type="button" className="btn ghost" onClick={() => { forgetUnknownAddress(); setShown(false); }}>
        {t("common.dismiss")}
      </button>
    </div>
  );
}
