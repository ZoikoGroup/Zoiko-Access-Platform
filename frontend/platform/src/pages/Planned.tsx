import type { NavItem } from "../nav";
import { Card, Pill } from "../ui";

import { t } from "@shared/i18n";
export function Planned({ item }: { item: NavItem }) {
  return (
    <>
      <div className="hero"><div>
        <h1>{item.label}</h1>
        <p>{t("clin.plannedLead")}</p>
      </div></div>
      <div className="grid">
        <Card title={<>{item.label} <Pill kind="warn">{t("planned.notBuilt")}</Pill></>}>
          <div className="empty">{item.waitsFor}</div>
        </Card>
      </div>
    </>
  );
}
