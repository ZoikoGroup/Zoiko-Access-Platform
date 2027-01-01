/**
 * Read-only mode (GHE-15 C-07, DEV-467; see docs/FRONTEND-API-NOTE.md).
 *
 * During a failover the backend accepts reads only. Every answer then carries
 * `X-Zoiko-Read-Only: 1`, and every write is refused with 503 `fields: ["read_only"]`: nothing
 * was done. Each app's request wrapper calls `noteReadOnly(res)` on every answer, and turns a
 * refusal into `readOnlyMessage(...)` so the person never sees it as saved. `<ReadOnlyBanner />`
 * shows while the last answer said read-only, and goes away by itself on the next normal answer.
 */
import { useSyncExternalStore } from "react";
import { t } from "./i18n";

export const READ_ONLY_HEADER = "X-Zoiko-Read-Only";

let readOnly = false;
const listeners = new Set<() => void>();

function set(value: boolean): void {
  if (value === readOnly) return;
  readOnly = value;
  listeners.forEach((notify) => notify());
}

/** Call with every answer from `/api/v1/`. */
export function noteReadOnly(res: Response): void {
  set(res.headers.get(READ_ONLY_HEADER) === "1");
}

/** True for the "nothing was done, try again later" refusal (also when the database itself refused). */
export function isReadOnlyRefusal(status: number, body: unknown): boolean {
  const fields = typeof body === "object" && body !== null ? (body as { fields?: unknown }).fields : undefined;
  return status === 503 && Array.isArray(fields) && fields.includes("read_only");
}

/** True when the server could not reach its records (DEV-798): nothing was done, try again soon. */
export function isDatabaseRefusal(status: number, body: unknown): boolean {
  const fields = typeof body === "object" && body !== null ? (body as { fields?: unknown }).fields : undefined;
  return status === 503 && Array.isArray(fields) && fields.includes("database");
}

/** The words to show for a read-only or records-unreachable refusal, or null for any other answer. */
export function readOnlyMessage(status: number, body: unknown): string | null {
  if (isDatabaseRefusal(status, body)) return t("common.databaseRefused");
  if (!isReadOnlyRefusal(status, body)) return null;
  set(true);
  return t("common.readOnlyRefused");
}

/** For disabling save buttons while changes are paused. */
export function useReadOnly(): boolean {
  return useSyncExternalStore(
    (notify) => { listeners.add(notify); return () => { listeners.delete(notify); }; },
    () => readOnly,
  );
}

export function ReadOnlyBanner() {
  const on = useReadOnly();
  if (!on) return null;
  return <div className="notice" role="status">{t("common.readOnlyBanner")}</div>;
}
