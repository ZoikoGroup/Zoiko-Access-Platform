import { t } from "@shared/i18n";
import { Card, Pill } from "../ui";

export function Planned({ title, waitsFor }: { title: string; waitsFor: string }) {
  return (
    <>
      <div className="hero"><div>
        <h1>{title}</h1>
        <p>{t("planned.lead")}</p>
      </div></div>
      <div className="grid">
        <Card title={<>{title} <Pill kind="warn">{t("planned.notBuilt")}</Pill></>}>
          <div className="empty">{waitsFor}</div>
        </Card>
      </div>
    </>
  );
}
