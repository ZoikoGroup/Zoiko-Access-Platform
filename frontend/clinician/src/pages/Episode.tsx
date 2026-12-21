import { useEffect, useState } from "react";
import { t } from "@shared/i18n";
import { episodeChain } from "@shared/episode";
import { getNotes, getPatientRequests, getPrescriptions, type Prescription } from "../api";
import type { Note } from "../types";
import { Pill, type PillKind } from "../ui";

/** DEV-742: one problem's whole story for the doctor. The visits are those linked by "this visit
 *  follows up" (DEV-741); tests and prescriptions are this patient's from the first visit until
 *  the last one (or today, while a follow-up is still to come). They are not linked to a visit,
 *  and the panel says so. Built from lists the doctor may already read: nothing new is opened. */

type Row = { day: string; kind: "visit" | "test" | "medicine"; title: string; detail: string; pill?: [PillKind, string]; noteId?: string };

export function episodeNotes(start: string, notes: Note[]): Note[] {
  return episodeChain(start, notes.filter((n) => n.state !== "superseded"));
}

const FLAG: Record<string, PillKind> = { normal: "ok", abnormal: "warn", critical: "bad" };

export function Episode({ noteId, person, onOpen }: { noteId: string; person: string; onOpen: (id: string) => void }) {
  const [rows, setRows] = useState<Row[] | null>(null);
  const [until, setUntil] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    Promise.all([getNotes(person), getPatientRequests(person), getPrescriptions(person).catch(() => [] as Prescription[])])
      .then(([notes, requests, meds]) => {
        const visits = episodeNotes(noteId, notes);
        if (!visits.length) { setRows([]); return; }
        const first = visits[0].note_date;
        const last = visits[visits.length - 1];
        const open = !!last.has_follow_up;            // a follow-up still to come: up to today
        const end = open ? new Date().toISOString().slice(0, 10) : last.note_date;
        const inside = (iso: string) => iso.slice(0, 10) >= first && iso.slice(0, 10) <= end;
        const out: Row[] = visits.map((n) => ({
          day: n.note_date, kind: "visit", noteId: n.id,
          title: n.follows_up ? t("clin.ep.followUpVisit") : t("clin.ep.visit"),
          detail: n.mine ? t("clin.note.byYou") : t("clin.note.writtenBy", { name: n.author_name || t("clin.note.colleague") }),
          pill: n.state === "draft" ? ["warn", t("clin.ep.draft")] : n.has_follow_up ? ["info", t("clin.ep.askedFollowUp")] : undefined,
        }));
        for (const r of requests.filter((x) => x.kind === "lab_order" && inside(x.created_at))) {
          out.push({ day: r.created_at.slice(0, 10), kind: "test", title: r.label,
            detail: t("clin.ep.testAt", { partner: r.partner, state: r.state.replace(/_/g, " ") }),
            pill: r.result_flag && FLAG[r.result_flag] ? [FLAG[r.result_flag], r.result_flag] : undefined });
        }
        for (const m of meds.filter((x) => inside(x.created_at))) {
          out.push({ day: m.created_at.slice(0, 10), kind: "medicine", title: `${m.medicine} (${m.quantity})`,
            detail: m.pharmacy ? t("clin.ep.medAt", { pharmacy: m.pharmacy, state: (m.fulfilment || m.pharmacy_state || m.state).replace(/_/g, " ") }) : m.state });
        }
        const order = { visit: 0, test: 1, medicine: 2 };
        out.sort((a, b) => a.day.localeCompare(b.day) || order[a.kind] - order[b.kind]);
        setUntil(open ? t("clin.ep.untilToday") : t("clin.ep.untilLast", { date: end }));
        setRows(out);
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : t("common.couldNotLoad")));
  }, [noteId, person]);
  if (error) return <div className="error" role="alert">{error}</div>;
  if (rows === null) return <div className="empty">{t("common.loading")}</div>;
  return (
    <div role="region" aria-label={t("clin.ep.title")} style={{ marginTop: 8 }}>
      <b>{t("clin.ep.title")}</b>
      <ol style={{ margin: "6px 0", paddingLeft: 20 }}>
        {rows.map((r, i) => (
          <li key={i} style={{ marginBottom: 4 }}>
            <span className="mono">{r.day}</span> · <b>{t(`clin.ep.kind.${r.kind}`)}</b>: {r.title}
            {r.pill && <> <Pill kind={r.pill[0]}>{r.pill[1]}</Pill></>}
            <small style={{ display: "block" }}>{r.detail}
              {r.noteId && r.noteId !== noteId && <> <button className="btn ghost" onClick={() => onOpen(r.noteId as string)}>{t("clin.msg.open")}</button></>}</small>
          </li>
        ))}
      </ol>
      <small>{t("clin.ep.howBuilt", { until })}</small>
    </div>
  );
}
