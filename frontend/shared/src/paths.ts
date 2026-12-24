// Real addresses for each screen (URL path architecture v1.0, sections 13 to 15; DEV-446).
//
// No router library: each app keeps its page as before, and this only keeps the address bar in
// step with it. Opening a page pushes its address; Back and Forward show the page of the address;
// a typed or bookmarked address opens its page. The old `?page=<id>` still works.
//
// The document's rules kept here: lowercase, hyphens, no trailing slash, nothing about a person
// in the path or query (only the page and an opaque record id). The server still checks every
// request; an address grants nothing.
import { useCallback, useEffect, useState } from "react";

/** One app's addresses. `pages` maps a page id to its path under `base` ("" for the base itself),
 *  or to a whole path starting with "/" (the document's `/account/...` pages); `extra` maps
 *  further addresses that open a page without being its own address. */
export interface PathTable<P extends string> {
  base: string;
  pages: Partial<Record<P, string>>;
  extra?: Record<string, P>;
  home: P;
}

const SAFE_ID = /^[A-Za-z0-9_-]{1,64}$/;

function clean(pathname: string): string {
  const p = pathname.toLowerCase().replace(/\/+$/, "");
  return p === "" ? "/" : p;
}

/** The page (and record id, if any) an address names, or null if it names none of ours. */
export function pageFromPath<P extends string>(table: PathTable<P>, pathname: string): { page: P; id: string } | null {
  const raw = pathname.replace(/\/+$/, "") || "/";
  const path = clean(pathname);
  if (table.extra?.[path]) return { page: table.extra[path], id: "" };
  for (const [page, sub] of Object.entries(table.pages) as [P, string][]) {
    if (sub?.startsWith("/") && path === sub.toLowerCase()) return { page, id: "" };
  }
  const base = table.base.toLowerCase();
  if (path === base) return { page: table.home, id: "" };
  if (!path.startsWith(`${base}/`)) return null;
  const rest = path.slice(base.length + 1).split("/");
  const restRaw = raw.slice(base.length + 1).split("/");          // record ids keep their case
  for (const [page, sub] of Object.entries(table.pages) as [P, string][]) {
    if (!sub || sub.startsWith("/")) continue;
    const parts = sub.split("/");
    if (rest.length === parts.length && parts.every((x, i) => x === rest[i])) return { page, id: "" };
    if (rest.length === parts.length + 1 && parts.every((x, i) => x === rest[i]) && SAFE_ID.test(restRaw[parts.length])) {
      return { page, id: restRaw[parts.length] };
    }
  }
  return null;
}

/** The address of a page (and record). Pages with no address of their own keep the base and say
 *  which page in `?page=`, as before. */
export function pathFor<P extends string>(table: PathTable<P>, page: P, id = ""): string {
  if (page === table.home && !id) return table.base;
  const sub = table.pages[page];
  if (sub === undefined) return `${table.base}?page=${encodeURIComponent(page)}`;
  const tail = id && SAFE_ID.test(id) ? `/${encodeURIComponent(id)}` : "";
  if (sub.startsWith("/")) return sub;
  return sub ? `${table.base}/${sub}${tail}` : `${table.base}${tail}`;
}

// GHE-16 TC38 (DEV-682): an address that names none of this app's pages (an old bookmark, a
// mistyped or out-of-date link) opens the home page AND says so, once, instead of silently.
let lostAddress = false;

/** True when the address this tab opened with named no page here. */
export function openedWithUnknownAddress(): boolean {
  return lostAddress;
}

export function forgetUnknownAddress(): void {
  lostAddress = false;
}

function fromLocation<P extends string>(table: PathTable<P>, known: (p: string) => p is P): { page: P; id: string } {
  const byPath = pageFromPath(table, window.location.pathname);
  const asked = new URLSearchParams(window.location.search).get("page") ?? "";
  if (asked && known(asked) && (!byPath || byPath.page === table.home)) return { page: asked, id: "" };
  const path = clean(window.location.pathname);
  // The sign-in addresses are not lost links: the app is still on /login for a moment after signing in.
  if ((!byPath && path !== "/" && !isAuthAddress(path)) || (asked && !known(asked))) lostAddress = true;
  return byPath ?? { page: table.home, id: "" };
}

/** The current page and record id, kept in step with the address bar. `go` opens a page (adding
 *  an entry to the history unless `replace`); Back and Forward change the page. The query string
 *  (a sign-in link's `?action=`, for example) is left alone except `page`. */
export function usePathPage<P extends string>(table: PathTable<P>, known: (p: string) => p is P) {
  const [where, setWhere] = useState(() => fromLocation(table, known));

  useEffect(() => {
    // Write the canonical address once (a bare `/` or an old `?page=` becomes the real path).
    const target = pathFor(table, where.page, where.id);
    if (`${window.location.pathname}${pageQuery()}` !== target) {
      window.history.replaceState(window.history.state, "", target + otherQuery(target));
    }
    const back = () => setWhere(fromLocation(table, known));
    window.addEventListener("popstate", back);
    return () => window.removeEventListener("popstate", back);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const go = useCallback((page: P, id = "", replace = false) => {
    const target = pathFor(table, page, id);
    setWhere({ page, id });
    if (`${window.location.pathname}${pageQuery()}` === target) return;
    if (replace) window.history.replaceState(null, "", target);
    else window.history.pushState(null, "", target);
    window.scrollTo?.(0, 0);
  }, [table]);

  return { page: where.page, id: where.id, go };
}

function pageQuery(): string {
  const page = new URLSearchParams(window.location.search).get("page");
  return page ? `?page=${encodeURIComponent(page)}` : "";
}

function otherQuery(target: string): string {
  const q = new URLSearchParams(window.location.search);
  q.delete("page");
  const rest = q.toString();
  if (!rest) return "";
  return (target.includes("?") ? "&" : "?") + rest;
}

// ---- Sign-in addresses (URL path architecture v1.0, section 13; DEV-447) ----------------------
// Signed out, every app shows its sign-in at /login (the patient's reset request at
// /auth/forgot-password) and remembers, for this tab only, the address that was asked for; once
// signed in it goes back there. Email links are moved to /auth/verify, /auth/reset-password or
// /auth/invite at once, with their one-time token out of the address (see LinkActions).

const NEXT = "zoiko.next";

function remember(key: string, value: string | null) {
  try {
    if (value) window.sessionStorage.setItem(key, value);
    else window.sessionStorage.removeItem(key);
  } catch { /* a private window: the person simply lands on the home page */ }
}

function recall(key: string): string {
  try { return window.sessionStorage.getItem(key) ?? ""; } catch { return ""; }
}

const isAuthAddress = (path: string) => path === "/login" || path.startsWith("/auth/");

/** Keep the address at /login while signed out, and return to the address asked for after. */
export function useSignInAddress(signedIn: boolean, linkOpen: boolean, opts: { forgot?: boolean } = {}) {
  useEffect(() => {
    if (linkOpen) return;
    const here = window.location.pathname.toLowerCase().replace(/\/+$/, "") || "/";
    if (!signedIn) {
      if (here === "/login" || (opts.forgot && here === "/auth/forgot-password")) return;
      // Only the path and an old ?page= are kept: never a token, a password or anything else.
      if (!isAuthAddress(here)) remember(NEXT, window.location.pathname + pageQuery());
      window.history.replaceState({}, "", "/login");
      return;
    }
    const next = recall(NEXT);
    remember(NEXT, null);
    if (!next && !isAuthAddress(here)) return;
    // Only our own paths: never another site, never a sign-in page again.
    const safe = next.startsWith("/") && !next.startsWith("//") && !isAuthAddress(next.split("?")[0]) ? next : "/";
    window.history.replaceState({}, "", safe);
    window.dispatchEvent(new PopStateEvent("popstate"));      // the page follows the address
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [signedIn, linkOpen]);
}

/** Show a sign-in screen's own address (the patient's "forgot password" tab). */
export function showSignInAddress(path: "/login" | "/auth/forgot-password") {
  if (window.location.pathname !== path) window.history.replaceState({}, "", path);
}
