import { useState } from "react";
import { getProgram, programStep } from "../api";
import type { Shown } from "../types";
import { Card, StatCard } from "../ui";
import { t } from "@shared/i18n";
import { Gate, useLoad } from "../useLoad";
import { ProgrammeLinks } from "./ProgrammeLinks";

function count(s: Shown, k: number): { value: string; note?: string } {
  return s.hidden ? { value: t("part.prog.hidden"), note: t("part.prog.fewer", { k }) } : { value: String(s.value) };
}

function Editor({ onDone }: { onDone: (said?: string) => void }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const refs = text.split(/[\s,;]+/).filter(Boolean);

  async function run(step: "enrol" | "withdraw") {
    setBusy(true); setError("");
    try {
      const r = await programStep(step, refs);
      setText("");
      onDone(step === "enrol" ? t("part.prog.enrolled", { n: r.added ?? 0, already: r.already_enrolled ?? 0 }) : t("part.prog.withdrawnN", { n: r.withdrawn ?? 0 }));
    } catch (err) {
      setError((err as { code?: string }).code === "VALIDATION_FAILED"
        ? t("part.prog.refRule")
        : err instanceof Error ? err.message : t("common.didNotWork"));
    } finally { setBusy(false); }
  }

  return (
    <div className="ref-form">
      <label>{t("part.prog.refsLabel")}
        <textarea value={text} onChange={(e) => setText(e.target.value)} placeholder="emp-0001, emp-0002" />
      </label>
      <small>{t("part.prog.refsNote")}</small>
      {error && <div className="error" role="alert">{error}</div>}
      <div style={{ display: "flex", gap: 8 }}>
        <button className="btn" disabled={busy || refs.length === 0} onClick={() => void run("enrol")}>{t("part.prog.enrol")} {refs.length || ""}</button>
        <button className="btn ghost" disabled={busy || refs.length === 0} onClick={() => void run("withdraw")}>{t("part.prog.withdraw")} {refs.length || ""}</button>
      </div>
    </div>
  );
}

export function Programme() {
  const [n, setN] = useState(0);
  const [said, setSaid] = useState("");       // kept here so a reload does not erase it
  return <ProgrammeInner key={n} said={said} onChanged={(m) => { setSaid(m ?? ""); setN(n + 1); }} />;
}

function ProgrammeInner({ onChanged, said }: { onChanged: (said?: string) => void; said: string }) {
  const summary = useLoad(getProgram, 60_000);
  return (
    <>
      <div className="hero"><div>
        <h1>{t("part.nav.programme")}</h1>
        <p>{t("part.prog.lead")}</p>
      </div></div>
      <Gate result={summary}>
        {(s) => (
          <div className="grid">
            <StatCard icon="patients" label={t("part.prog.enrolledLabel")} {...count(s.enrolled, s.min_group)} />
            <StatCard icon="referrals" label={t("part.prog.withdrawnLabel")} {...count(s.withdrawn, s.min_group)} />
            <Card title={t("part.prog.enrolTitle")}>
              <Editor onDone={onChanged} />
              {said && <div className="success" role="status">{said}</div>}
            </Card>
            <ProgrammeLinks />
          </div>
        )}
      </Gate>
    </>
  );
}
