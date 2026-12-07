import { useCallback, useEffect, useMemo, useState } from "react";
import { t, formatWhen } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { getClinicNotices, getPatients, recallClinicNotice, sendClinicNotice, type ClinicNotice, type NoticeBatch, type NoticeWithheld } from "../api";
import type { PatientRow } from "../types";
import { Card } from "../ui";

const WHY: Record<NoticeWithheld["reason"], MessageKey> = {
  not_found: "ops.notice.whyNotFound",
  not_this_clinic: "ops.notice.whyNotThisClinic",
  deceased: "ops.notice.whyDeceased",
  no_marketing_consent: "ops.notice.whyNoConsent",
};

function newKey(): string {
  return `notice-${crypto.randomUUID()}`;
}

/** One notice from the clinic to many of its patients (GHE-16 TC16, DEV-433). The administrator
 *  picks a notice from a fixed list and the patients; anyone not approved is held back and named. */
export function ClinicNotices() {
  const [notices, setNotices] = useState<ClinicNotice[]>([]);
  const [patients, setPatients] = useState<PatientRow[]>([]);
  const [notice, setNotice] = useState("");
  const [search, setSearch] = useState("");
  const [chosen, setChosen] = useState<Set<string>>(new Set());
  const [key, setKey] = useState(newKey);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState<{ sent: number; withheld: NoticeWithheld[] } | null>(null);
  const [batches, setBatches] = useState<NoticeBatch[]>([]);
  const [recalled, setRecalled] = useState("");

  const load = useCallback(async () => {
    const r = await getClinicNotices();
    setNotices(r.notices); setBatches(r.batches);
    setNotice((now) => now || (r.notices[0]?.code ?? ""));
  }, []);
  useEffect(() => {
    load().catch(() => setNotices([]));
    getPatients().then(setPatients).catch(() => setPatients([]));
  }, [load]);

  async function recall(b: NoticeBatch) {
    if (!window.confirm(t("ops.notice.recallConfirm"))) return;
    setBusy(true); setError(""); setRecalled("");
    try {
      const { batch } = await recallClinicNotice(b.id);
      setRecalled(t("ops.notice.recalled", { removed: batch.removed_in_app, stopped: batch.stopped, out: batch.already_out }));
      await load();
    } catch (e) {
      const code = (e as { code?: string }).code;
      setError(code === "CONFLICT_VERSION" ? t("ops.notice.alreadyRecalled") : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }

  const names = useMemo(() => new Map(patients.map((p) => [p.id, p.patient_name || p.id])), [patients]);
  const shown = useMemo(() => {
    const q = search.trim().toLowerCase();
    return patients.filter((p) => !q || (p.patient_name ?? "").toLowerCase().includes(q) || p.id.toLowerCase().includes(q));
  }, [patients, search]);
  const preview = notices.find((n) => n.code === notice);

  function toggle(id: string) {
    const next = new Set(chosen);
    if (next.has(id)) next.delete(id); else next.add(id);
    setChosen(next);
  }

  async function send() {
    setBusy(true); setError(""); setDone(null);
    try {
      const r = await sendClinicNotice(notice, [...chosen], key);
      setDone({ sent: r.result.sent, withheld: r.withheld });
      setChosen(new Set()); setKey(newKey()); await load();
    } catch (e) {
      const code = (e as { code?: string }).code;
      setError(code === "POLICY_DENIED" ? t("ops.notice.notAllowed") : e instanceof Error ? e.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }

  if (notices.length === 0) return null;
  return (
    <Card title={t("ops.notice.title")} sub={t("ops.notice.sub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {done && (
        <div className="success" role="status">
          {t("ops.notice.sent", { n: done.sent })}
          {done.withheld.length > 0 && (
            <>
              {" "}{t("ops.notice.heldBack", { n: done.withheld.length })}
              <ul style={{ margin: "4px 0 0" }}>
                {done.withheld.map((w) => <li key={w.person}>{names.get(w.person) ?? w.person}: {t(WHY[w.reason])}</li>)}
              </ul>
            </>
          )}
        </div>
      )}
      <div className="profile-form">
        <label>{t("ops.notice.which")}
          <select value={notice} onChange={(e) => setNotice(e.target.value)}>
            {notices.map((n) => <option key={n.code} value={n.code}>{n.title}</option>)}
          </select>
        </label>
        {preview && <small>{t("ops.notice.patientsSee")} “{preview.body}”</small>}
        <label>{t("ops.notice.find")}
          <input value={search} onChange={(e) => setSearch(e.target.value)} />
        </label>
      </div>
      <fieldset style={{ border: 0, padding: 0, margin: "8px 0", maxHeight: 260, overflowY: "auto" }}>
        <legend>{t("ops.notice.choose", { n: chosen.size })}</legend>
        <button type="button" className="btn ghost" onClick={() => setChosen(new Set([...chosen, ...shown.map((p) => p.id)]))}>{t("ops.notice.chooseShown")}</button>{" "}
        <button type="button" className="btn ghost" onClick={() => setChosen(new Set())}>{t("ops.notice.clear")}</button>
        {shown.map((p) => (
          <div key={p.id}>
            <label><input type="checkbox" checked={chosen.has(p.id)} onChange={() => toggle(p.id)} /> {p.patient_name || p.id}</label>
          </div>
        ))}
      </fieldset>
      <button className="btn" disabled={busy || !notice || chosen.size === 0 || chosen.size > 500} onClick={() => void send()}>
        {t("ops.notice.send", { n: chosen.size })}
      </button>
      {chosen.size > 500 && <small> {t("ops.notice.tooMany")}</small>}
      {batches.length > 0 && (
        <>
          <h3 style={{ marginBottom: 4 }}>{t("ops.notice.sentBefore")}</h3>
          {recalled && <div className="success" role="status">{recalled}</div>}
          <ul style={{ marginTop: 0 }}>
            {batches.map((b) => (
              <li key={b.id}>
                {notices.find((n) => n.code === b.notice)?.title ?? b.notice}{" "}
                <small>{formatWhen(b.sent_at)} · {t("ops.notice.sentCount", { n: b.sent })}</small>{" "}
                {b.recalled_at
                  ? <small>· {t("ops.notice.recalledSummary", { stopped: b.stopped, out: b.already_out })}</small>
                  : <button type="button" className="btn ghost" disabled={busy} onClick={() => void recall(b)}>{t("ops.notice.recall")}</button>}
              </li>
            ))}
          </ul>
        </>
      )}
    </Card>
  );
}
