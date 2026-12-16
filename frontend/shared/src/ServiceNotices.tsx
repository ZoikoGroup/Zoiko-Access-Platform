import { useEffect, useState } from "react";
import { formatDate, t } from "./i18n";

export interface ServiceNotice { day: string; notice: string }

/** What Zoiko has said about serious problems it has fixed (GHE-18 G-10). Shows nothing when there
 *  is nothing to say, or when it cannot be read: it must never block the page under it. */
export function ServiceNotices({ load }: { load: () => Promise<ServiceNotice[]> }) {
  const [notices, setNotices] = useState<ServiceNotice[]>([]);
  useEffect(() => { load().then((n) => setNotices(n ?? [])).catch(() => setNotices([])); }, [load]);
  if (notices.length === 0) return null;
  return (
    <div className="notice" role="status" style={{ marginBottom: 16, overflowWrap: "anywhere" }}>
      <b>{t("shared.restored.title")}</b>
      <ul style={{ margin: "6px 0 0", paddingInlineStart: 18 }}>
        {notices.map((n) => <li key={n.day + n.notice}>{formatDate(n.day)}: {n.notice}</li>)}
      </ul>
    </div>
  );
}
