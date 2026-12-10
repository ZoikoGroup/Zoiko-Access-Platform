import { t } from "@shared/i18n";
import { Card } from "../ui";

export function Documents() {
  return (
    <>
      <div className="hero"><div>
        <h1>{t("part.nav.documents")}</h1>
        <p>{t("part.doc.lead")}</p>
      </div></div>
      <div className="grid">
        <Card title={t("part.doc.apiTitle")}>
          <p style={{ margin: "0 0 8px" }}>{t("part.doc.apiText")}</p>
          <a className="btn" href="/api/v1/openapi.json" target="_blank" rel="noopener">{t("part.doc.openApi")}</a>
        </Card>
        <Card title={t("part.doc.publicTitle")}>
          <p style={{ margin: "0 0 8px" }}>{t("part.doc.publicCalls")} <code>/api/public/v1/</code> {t("part.doc.publicWithKey")} <code>Authorization: Bearer &lt;key id&gt;:&lt;secret&gt;</code>. <code>ping</code> {t("part.doc.publicPing")} <code>services</code> {t("part.doc.publicServices")}</p>
          <a className="btn" href="/api/public/v1/openapi.json" target="_blank" rel="noopener">{t("part.doc.openPublic")}</a>
        </Card>
        <Card title={t("part.doc.eventsTitle")}>
          <p style={{ margin: "0 0 8px" }}>{t("part.doc.eventsText")}</p>
          <a className="btn" href="/api/v1/asyncapi.json" target="_blank" rel="noopener">{t("part.doc.openAsync")}</a>
        </Card>
        <Card title={t("part.doc.goodToKnow")}>
          <ul style={{ margin: 0, paddingInlineStart: 18 }}>
            <li>{t("part.doc.know1")}</li>
            <li>{t("part.doc.know2")}</li>
            <li>{t("part.doc.know3")}</li>
          </ul>
        </Card>
      </div>
    </>
  );
}
