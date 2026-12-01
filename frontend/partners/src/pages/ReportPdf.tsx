import { useEffect, useState } from "react";
import { getAttachments, uploadReportPdf, type Attachment } from "../api";
import { Pill } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const SCAN: Record<Attachment["scan"], { text: MessageKey; kind: "ok" | "warn" | "bad" }> = {
  pending: { text: "clin.res.scanPending", kind: "warn" },
  clean: { text: "part.pdf.checked", kind: "ok" },
  infected: { text: "part.pdf.virus", kind: "bad" },
};

/** Attach the lab's PDF report to a delivered result (DEV-345). Only the treating doctor opens it. */
export function ReportPdf({ requestId, token }: { requestId: string; token: string }) {
  const [files, setFiles] = useState<Attachment[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => { getAttachments(requestId).then(setFiles).catch(() => setFiles([])); }, [requestId]);
  async function send(file: File | undefined) {
    if (!file) return;
    setBusy(true); setError("");
    try { const a = await uploadReportPdf(requestId, file); setFiles([...files, a]); }
    catch (e) {
      const code = (e as { code?: string }).code;
      setError(code === "VALIDATION_FAILED" ? t("part.pdf.onlyPdf")
        : code === "CONFLICT_VERSION" ? t("part.pdf.noMore")
        : e instanceof Error ? e.message : t("part.pdf.failed"));
    } finally { setBusy(false); }
  }
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
      {files.map((f) => (
        <small key={f.id}>{f.filename} ({t("clin.res.kb", { n: Math.ceil(f.size / 1024) })}) <Pill kind={SCAN[f.scan].kind}>{t(SCAN[f.scan].text)}</Pill></small>
      ))}
      {files.length < 5 && (
        <label>{t("part.pdf.attach")}{" "}
          <input type="file" accept="application/pdf,.pdf" aria-label={t("part.pdf.for", { token })} disabled={busy}
            onChange={(e) => { void send(e.target.files?.[0]); e.target.value = ""; }} />
        </label>
      )}
      <small>{t("part.pdf.onlyDoctor")}</small>
      {error && <div className="error" role="alert">{error}</div>}
    </div>
  );
}
