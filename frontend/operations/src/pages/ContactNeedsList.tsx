import { useCallback, useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { OlderButton, usePagedLoad } from "@shared/paging";
import { getContactNeedsList, type ContactNeedsPage, type ContactNeedsRow } from "../api";
import { useLoad, type Loaded } from "../useLoad";
import { Card, Patient, Table } from "../ui";

/** The clinic's patients who need contacting another way, or have an access need (GHE-16 TC39,
 *  DEV-617): to plan letters, calls, interpreters and large print. Narrow it to one need or way.
 *  Fifty at a time with "Show older" (DEV-620); every look is recorded in the audit log. */
export function ContactNeedsList({ onOpen }: { onOpen: (person: string) => void }) {
  const [need, setNeed] = useState("");
  const [way, setWay] = useState("");
  const [version, setVersion] = useState(0);       // a new filter reloads the list
  const load = useCallback(() => getContactNeedsList(need, way), [need, way]);
  const first = useLoad(load, 60_000, version);
  return <NeedsTable key={`${need}|${way}|${version}`} first={first} need={need} way={way}
    onNeed={(n) => { setNeed(n); setVersion((v) => v + 1); }}
    onWay={(w) => { setWay(w); setVersion((v) => v + 1); }} onOpen={onOpen} />;
}

function NeedsTable({ first, need, way, onNeed, onWay, onOpen }: {
  first: Loaded<ContactNeedsPage>; need: string; way: string;
  onNeed: (n: string) => void; onWay: (w: string) => void; onOpen: (person: string) => void;
}) {
  const { result, more, hasMore, busy, error } = usePagedLoad(
    first, (cursor: string) => getContactNeedsList(need, way, cursor),
    (p: ContactNeedsPage) => p.patients, (r: ContactNeedsRow) => r.person);
  const data = first.data;
  const rows = result.data;
  const wayWord = (w: string) => t(`contactNeeds.way.${w}` as MessageKey);
  const needWord = (n: string) => t(`contactNeeds.need.${n}` as MessageKey);
  const needsCell = (p: ContactNeedsRow) => (
    <span>
      {p.needs.map(needWord).join(", ") || t("ops.lists.none")}
      {p.language && <small style={{ display: "block" }}>{t("ops.needsList.language", { language: p.language })}</small>}
      {(p.arrange ?? []).length > 0 && (
        <small style={{ display: "block" }}>{t("ops.needsList.arrange", { needs: (p.arrange ?? []).map(needWord).join(", ") })}</small>
      )}
    </span>
  );
  return (
    <Card title={t("ops.needsList.title")} sub={t("ops.needsList.sub")}>
      <div className="row" style={{ gap: 8, marginBottom: 8 }}>
        <label>{t("ops.needsList.need")}{" "}
          <select value={need} onChange={(e) => onNeed(e.target.value)}>
            <option value="">{t("ops.needsList.anyNeed")}</option>
            {(data?.needs ?? []).map((n) => <option key={n} value={n}>{needWord(n)}</option>)}
          </select>
        </label>
        <label>{t("ops.needsList.way")}{" "}
          <select value={way} onChange={(e) => onWay(e.target.value)}>
            <option value="">{t("ops.needsList.anyWay")}</option>
            {(data?.ways ?? []).map((w) => <option key={w} value={w}>{wayWord(w)}</option>)}
          </select>
        </label>
      </div>
      {first.error ? <div className="error" role="alert">{first.error}</div> : !rows ? <p>{t("common.loading")}</p> : (
        <>
          <Table headers={[t("ops.needsList.colPatient"), t("ops.needsList.colWay"), t("ops.needsList.colNeeds"), t("ops.needsList.colNote"), ""]}
            empty={t("ops.needsList.empty")}
            rows={rows.map((p) => [
              <Patient key="p" name={p.name} id={p.person} />,
              wayWord(p.preferred_way),
              needsCell(p),
              p.note,
              <button key="o" className="btn ghost" onClick={() => onOpen(p.person)}>{t("ops.needsList.open")}</button>,
            ])} />
          <OlderButton hasMore={hasMore} busy={busy} error={error} label={t("ops.needsList.showOlder")} onMore={more} />
        </>
      )}
    </Card>
  );
}
