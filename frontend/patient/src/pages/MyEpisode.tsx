import { useEffect, useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { episodeChain } from "@shared/episode";
import { getMyNotesPage, getMyRequests, type MyNote } from "../api";

/** DEV-815: the patient's whole story of one problem, in plain words: their visits linked by
 *  "this visit follows up", and their tests and medicines from the first visit until the last (or
 *  today, while a follow-up is still to come). Only what they can already see elsewhere. */

const TEST: Record<string, MessageKey> = {
  requested: "ep.test.asked", accepted: "ep.test.asked", in_progress: "ep.test.inProgress",
  result_available: "ep.test.ready", reviewed: "ep.test.reviewed", declined: "ep.test.notDone",
  cancelled: "ep.test.notDone", withdrawn: "ep.test.withdrawn",
};

async function allMyNotes(): Promise<MyNote[]> {
  const out: MyNote[] = [];
  let cursor: string | null | undefined;
  for (let i = 0; i < 20; i++) {                    // a person's own notes: a few pages at most
    const page = await getMyNotesPage(cursor);
    out.push(...page.notes);
    cursor = page.next_cursor;
    if (!cursor) break;
  }
  return out;
}

export function MyEpisode({ noteId, onOpen }: { noteId: string; onOpen: (id: string) => void }) {
  const [rows, setRows] = useState<{ day: string; text: string; id?: string }[] | null>(null);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState("");
  useEffect(() => {
    Promise.all([allMyNotes(), getMyRequests()]).then(([notes, requests]) => {
      const visits = episodeChain(noteId, notes.filter((n) => !n.corrected));
      if (!visits.length) { setRows([]); return; }
      const first = visits[0].note_date;
      const last = visits[visits.length - 1];
      const stillOpen = !!last.has_follow_up;      // the last visit asked for one still to come
      const end = stillOpen ? new Date().toISOString().slice(0, 10) : last.note_date;
      const inside = (iso: string) => iso.slice(0, 10) >= first && iso.slice(0, 10) <= end;
      const out: { day: string; text: string; id?: string }[] = visits.map((n, i) => ({
        day: n.note_date, id: n.id,
        text: t(i === 0 ? "ep.visit" : "ep.followUpVisit", { doctor: n.author_name || t("notes.yourDoctor") }),
      }));
      for (const r of requests.filter((x) => inside(x.created_at) && x.kind !== "homecare_referral")) {
        out.push({ day: r.created_at.slice(0, 10),
          text: r.kind === "pharmacy_request"
            ? t("ep.medicine", { what: r.label, where: r.partner, state: r.fulfilment === "dispensed" ? t("care.dispensed") : t("ep.med.sent") })
            : t("ep.test", { what: r.label, state: t(TEST[r.state] ?? "ep.test.asked") }) });
      }
      out.sort((a, b) => a.day.localeCompare(b.day) || (a.id ? -1 : 0) - (b.id ? -1 : 0));
      setOpen(stillOpen);
      setRows(out);
    }).catch((e: unknown) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
  }, [noteId]);
  if (error) return <div className="error" role="alert">{error}</div>;
  if (rows === null) return <div className="empty">{t("common.loading")}</div>;
  return (
    <div role="region" aria-label={t("ep.title")} style={{ marginTop: 8 }}>
      <b>{t("ep.title")}</b>
      <ol style={{ margin: "6px 0", paddingLeft: 20 }}>
        {rows.map((r, i) => (
          <li key={i} style={{ marginBottom: 4 }}>
            <b>{r.day}</b>: {r.text}
            {r.id && r.id !== noteId && <> <button className="btn ghost" onClick={() => onOpen(r.id as string)}>{t("notes.read")}</button></>}
          </li>
        ))}
      </ol>
      <small>{t(open ? "ep.howOpen" : "ep.howDone")}</small>
    </div>
  );
}
