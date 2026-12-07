import { useCallback, useEffect, useState } from "react";
import { Card, Pill } from "./ui";
import { t } from "./i18n";

/** How an app calls the API as the signed-in person: GET without a body, POST with one. */
export type SecurityCall = <T>(path: string, body?: unknown) => Promise<T>;

const codeOf = (e: unknown) => (e as { code?: string } | null)?.code ?? "";
function why(e: unknown, wrong: string): string {
  const code = codeOf(e);
  return code === "VALIDATION_FAILED" ? wrong
    : code === "CONFLICT_VERSION" ? t("sh.sec.changed")
    : code === "NOT_FOUND" ? t("sh.sec.noPassword")
    : e instanceof Error ? e.message : t("sh.didNotWork");
}

interface Identity { id: string; provider_name: string; email: string; linked_at: string; unlinked_at: string | null }

function OutsideSignIns({ call }: { call: SecurityCall }) {
  const [rows, setRows] = useState<Identity[] | null>(null);
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setRows((await call<{ identities: Identity[] }>("auth/identities")).identities); }
    catch (e) { setError(why(e, t("sh.couldNotLoad"))); }
  }, [call]);
  useEffect(() => { void load(); }, [load]);
  async function change(id: string, step: "unlink" | "allow") {
    setBusy(true); setError("");
    try { await call(`auth/identities/${encodeURIComponent(id)}/${step}`, { password }); setPassword(""); await load(); }
    catch (e) { setError(why(e, t("sh.sec.wrongPassword"))); }
    finally { setBusy(false); }
  }
  return (
    <Card title={t("sh.sec.title")} sub={t("sh.sec.sub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {rows === null ? <div className="empty">{error ? t("sh.sec.couldNotLoad") : t("sh.loading")}</div>
        : rows.length === 0 ? <div className="empty">{t("sh.sec.none")}</div> : (
          <>
            <div className="profile-form">
              <label>{t("sh.sec.password")}
                <input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
              </label>
            </div>
            {rows.map((r) => (
              <div key={r.id} className="appt">
                <div className="info">
                  <b>{r.provider_name} <Pill kind={r.unlinked_at ? "warn" : "ok"}>{r.unlinked_at ? t("sh.sec.unlinked") : t("sh.sec.linked")}</Pill></b>
                  <small>{r.email || t("sh.sec.noEmail")} · {t("sh.sec.firstUsed", { date: new Date(r.linked_at).toLocaleDateString() })}</small>
                </div>
                <button className="btn ghost" disabled={busy || !password} onClick={() => void change(r.id, r.unlinked_at ? "allow" : "unlink")}>
                  {r.unlinked_at ? t("sh.sec.allowAgain") : t("sh.sec.unlink")}<span className="sr-only"> {r.provider_name}</span>
                </button>
              </div>
            ))}
          </>
        )}
    </Card>
  );
}

interface SignInSession {
  id: string; device: string; started_at: string; last_seen_at: string; expires_at: string; current: boolean;
}

/** Where this person is signed in (DEV-440): each other device can be signed out on its own,
 *  without signing out everywhere. This device is signed out with the usual Sign out. */
function Sessions({ call }: { call: SecurityCall }) {
  const [rows, setRows] = useState<SignInSession[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");
  const load = useCallback(async () => {
    try { setRows((await call<{ sessions: SignInSession[] }>("auth/sessions")).sessions); }
    catch (e) { setError(why(e, t("sh.couldNotLoad"))); }
  }, [call]);
  useEffect(() => { void load(); }, [load]);
  async function end(row: SignInSession) {
    setBusy(true); setError(""); setDone("");
    try {
      await call(`auth/sessions/${encodeURIComponent(row.id)}/end`, {});
      setDone(t("sh.ses.ended", { device: row.device || t("sh.ses.unknown") }));
      await load();
    } catch (e) { setError(why(e, t("sh.didNotWork"))); }
    finally { setBusy(false); }
  }
  const when = (iso: string) => new Date(iso).toLocaleString();
  return (
    <Card title={t("sh.ses.title")} sub={t("sh.ses.sub")}>
      {error && <div className="error" role="alert">{error}</div>}
      {done && <div className="success" role="status">{done}</div>}
      {rows === null ? <div className="empty">{error ? t("sh.sec.couldNotLoad") : t("sh.loading")}</div>
        : rows.length === 0 ? <div className="empty">{t("sh.ses.none")}</div> : rows.map((r) => (
          <div key={r.id} className="appt">
            <div className="info">
              <b>{r.device || t("sh.ses.unknown")} {r.current && <Pill kind="ok">{t("sh.ses.thisDevice")}</Pill>}</b>
              <small>{t("sh.ses.times", { started: when(r.started_at), seen: when(r.last_seen_at) })}</small>
            </div>
            {!r.current && (
              <button className="btn ghost" disabled={busy} onClick={() => void end(r)}>
                {t("sh.ses.end")}<span className="sr-only"> {r.device}</span>
              </button>
            )}
          </div>
        ))}
    </Card>
  );
}

/** The account page's security cards, shared by the five apps: where you are signed in, and
 *  outside sign-ins (Google, an organization's own). Two-step sign-in has its own card
 *  (TwoStep.tsx, DEV-380). */
export function SecurityCards({ call }: { call: SecurityCall }) {
  return <><Sessions call={call} /><OutsideSignIns call={call} /></>;
}
