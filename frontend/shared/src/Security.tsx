import { useCallback, useEffect, useState } from "react";
import { Card, Pill } from "./ui";

/** How an app calls the API as the signed-in person: GET without a body, POST with one. */
export type SecurityCall = <T>(path: string, body?: unknown) => Promise<T>;

const codeOf = (e: unknown) => (e as { code?: string } | null)?.code ?? "";
function why(e: unknown, wrong: string): string {
  const code = codeOf(e);
  return code === "VALIDATION_FAILED" ? wrong
    : code === "CONFLICT_VERSION" ? "That changed meanwhile. Reload the page and try again."
    : code === "NOT_FOUND" ? "This login has no password of its own, so there is nothing to protect here."
    : e instanceof Error ? e.message : "That did not work";
}

interface Identity { id: string; provider_name: string; email: string; linked_at: string; unlinked_at: string | null }

function OutsideSignIns({ call }: { call: SecurityCall }) {
  const [rows, setRows] = useState<Identity[] | null>(null);
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try { setRows((await call<{ identities: Identity[] }>("auth/identities")).identities); }
    catch (e) { setError(why(e, "Could not load")); }
  }, [call]);
  useEffect(() => { void load(); }, [load]);
  async function change(id: string, step: "unlink" | "allow") {
    setBusy(true); setError("");
    try { await call(`auth/identities/${encodeURIComponent(id)}/${step}`, { password }); setPassword(""); await load(); }
    catch (e) { setError(why(e, "That password is not right.")); }
    finally { setBusy(false); }
  }
  return (
    <Card title="Sign-in with other providers" sub="Google, or your organization's own sign-in, once you have used it here.">
      {error && <div className="error" role="alert">{error}</div>}
      {rows === null ? <div className="empty">{error ? "Could not load." : "Loading…"}</div>
        : rows.length === 0 ? <div className="empty">No other sign-in is linked to this login.</div> : (
          <>
            <div className="profile-form">
              <label>Your password (needed to unlink or allow)
                <input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
              </label>
            </div>
            {rows.map((r) => (
              <div key={r.id} className="appt">
                <div className="info">
                  <b>{r.provider_name} <Pill kind={r.unlinked_at ? "warn" : "ok"}>{r.unlinked_at ? "unlinked" : "linked"}</Pill></b>
                  <small>{r.email || "no email"} · first used {new Date(r.linked_at).toLocaleDateString()}</small>
                </div>
                <button className="btn ghost" disabled={busy || !password} onClick={() => void change(r.id, r.unlinked_at ? "allow" : "unlink")}>
                  {r.unlinked_at ? "Allow again" : "Unlink"}<span className="sr-only"> {r.provider_name}</span>
                </button>
              </div>
            ))}
          </>
        )}
    </Card>
  );
}

/** The account page's card of outside sign-ins (Google, an organization's own), shared by the five
 *  apps. Two-step sign-in has its own card (TwoStep.tsx, DEV-380). */
export function SecurityCards({ call }: { call: SecurityCall }) {
  return <OutsideSignIns call={call} />;
}
