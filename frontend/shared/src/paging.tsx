import { useCallback, useEffect, useRef, useState } from "react";
import { t } from "./i18n";

/** Build a cursor-paginated query string keeping any existing query parameters. */
export function pagePath(path: string, cursor?: string | null): string {
  const sep = path.includes("?") ? "&" : "?";
  return `${path}${sep}limit=50${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`;
}

/** Append unseen older items after the newest page, preserving order and avoiding duplicates. */
export function mergeUnique<T>(fresh: T[], older: T[], keyOf: (row: T) => string): T[] {
  const seen = new Set(fresh.map(keyOf));
  return [...fresh, ...older.filter((row) => !seen.has(keyOf(row)))];
}

/** Combine a periodic `useLoad` first-page loader with incremental "Show older" cursor paging. */
export function usePagedLoad<T, P extends { next_cursor?: string | null }, L extends { data: P | null }>(
  first: L,
  fetchPage: (cursor: string) => Promise<P>,
  itemsOf: (page: P) => T[],
  keyOf: (row: T) => string,
  resetKey = "",
) {
  const [older, setOlder] = useState<T[]>([]);
  const [cursor, setCursor] = useState<string | null | undefined>(undefined);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  // A different search starts again from its own first page.
  useEffect(() => { setOlder([]); setCursor(undefined); setError(""); }, [resetKey]);
  const next = older.length === 0 ? first.data?.next_cursor : cursor;

  async function more() {
    if (!next || busy) return;
    setBusy(true); setError("");
    try {
      const p = await fetchPage(next);
      setOlder((prev) => mergeUnique(prev, itemsOf(p), keyOf));
      setCursor(p.next_cursor ?? null);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.couldNotLoad"));
    } finally {
      setBusy(false);
    }
  }

  const result: Omit<L, "data"> & { data: T[] | null } = {
    ...first,
    data: first.data ? mergeUnique(itemsOf(first.data), older, keyOf) : null,
  };
  return { result, more, hasMore: Boolean(next), busy, error };
}

/** State helper for imperative-load lists supporting periodic refresh plus "Show older". */
export function usePagedList<T, P extends { next_cursor?: string | null }>(
  fetchPage: (cursor?: string | null) => Promise<P>,
  itemsOf: (page: P) => T[],
  keyOf: (row: T) => string,
) {
  const [fresh, setFresh] = useState<T[] | null>(null);
  const [older, setOlder] = useState<T[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const hasOlderRef = useRef(false);

  const applyFirst = useCallback((p: P) => {
    setFresh(itemsOf(p));
    if (!hasOlderRef.current) setCursor(p.next_cursor ?? null);
  }, [itemsOf]);

  const loadOlder = useCallback(async () => {
    if (!cursor || busy) return;
    setBusy(true); setError("");
    try {
      const p = await fetchPage(cursor);
      hasOlderRef.current = true;
      setOlder((prev) => mergeUnique(prev, itemsOf(p), keyOf));
      setCursor(p.next_cursor ?? null);
    } catch (e) {
      setError(e instanceof Error ? e.message : t("common.couldNotLoad"));
    } finally {
      setBusy(false);
    }
  }, [cursor, busy, fetchPage, itemsOf, keyOf]);

  const rows = fresh === null ? null : mergeUnique(fresh, older, keyOf);
  return { rows, applyFirst, loadOlder, hasMore: Boolean(cursor), busy, error };
}

export function OlderButton({
  hasMore,
  busy = false,
  error = "",
  label,
  onMore,
}: {
  hasMore: boolean;
  busy?: boolean;
  error?: string;
  label?: string;
  onMore: () => void | Promise<void>;
}) {
  if (!hasMore && !error) return null;
  return (
    <>
      {hasMore && (
        <div style={{ marginTop: 8 }}>
          <button className="btn ghost" disabled={busy} onClick={() => void onMore()}>
            {label ?? t("common.showOlder")}
          </button>
        </div>
      )}
      {error && <div className="error" role="alert">{error}</div>}
    </>
  );
}
