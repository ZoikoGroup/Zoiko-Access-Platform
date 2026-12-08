/**
 * The translation framework (decided 27 Nov 2026, DEV-402: English only for now, with the framework
 * built so more languages can be added).
 *
 *   t("auth.otherAccount", { name: "North Clinic" })      wording in the chosen language
 *   formatDate(iso) / formatNumber(n)                      in the chosen language's style
 *
 * Adding a language: write `locales/<code>.ts` as a `Partial<Record<MessageKey, string>>`, add it to
 * CATALOGUES, and list it in AVAILABLE. A key it does not have falls back to English, never to a
 * blank. Health wording needs an approved translator (and, for messages, template approval).
 * The chosen language is remembered in this browser only; nothing is sent to the server.
 */
import { en, type MessageKey } from "./locales/en";

export type Language = "en";
export const AVAILABLE: readonly { code: Language; name: string }[] = [{ code: "en", name: "English" }];
const CATALOGUES: Record<Language, Partial<Record<MessageKey, string>>> = { en };
const STORAGE_KEY = "zoiko.language";

let current: Language = "en";

const RIGHT_TO_LEFT = ["ar", "arc", "ckb", "dv", "fa", "he", "ks", "ps", "sd", "ug", "ur", "yi"];

/** Which way a language is written (GHE-16 TC35, DEV-591). "ar-EG" is judged as "ar". */
export function directionOf(tag: string): "rtl" | "ltr" {
  return RIGHT_TO_LEFT.includes(tag.toLowerCase().split("-")[0]) ? "rtl" : "ltr";
}

/** No right-to-left language is offered yet, so the mirrored layout can be previewed in one browser:
 *  localStorage "zoiko.direction" = "rtl". The words stay as they are. */
function previewDirection(): "rtl" | "" {
  try { return localStorage.getItem("zoiko.direction") === "rtl" ? "rtl" : ""; } catch { return ""; }
}

function isAvailable(code: string): code is Language {
  return AVAILABLE.some((l) => l.code === code);
}

/** The first of the browser's languages we have, else English. "en-GB" matches "en". */
export function pickLanguage(preferred: readonly string[]): Language {
  for (const tag of preferred) {
    const base = tag.toLowerCase().split("-")[0];
    if (isAvailable(base)) return base;
  }
  return "en";
}

export function language(): Language {
  return current;
}

export function setLanguage(code: string): Language {
  current = isAvailable(code) ? code : "en";
  try { localStorage.setItem(STORAGE_KEY, current); } catch { /* storage may be blocked */ }
  if (typeof document !== "undefined") {
    document.documentElement.lang = current;
    document.documentElement.dir = previewDirection() || directionOf(current);
  }
  return current;
}

/** Called once as an app starts: the remembered choice, else the browser's, else English. */
export function startLanguage(): Language {
  let saved = "";
  try { saved = localStorage.getItem(STORAGE_KEY) ?? ""; } catch { /* storage may be blocked */ }
  const nav = typeof navigator !== "undefined" ? navigator.languages ?? [navigator.language] : [];
  return setLanguage(saved && isAvailable(saved) ? saved : pickLanguage(nav));
}

export function t(key: MessageKey, vars?: Record<string, string | number>): string {
  const text = CATALOGUES[current][key] ?? en[key];
  if (!vars) return text;
  return text.replace(/\{(\w+)\}/g, (whole, name: string) =>
    name in vars ? String(vars[name]) : whole);
}

export function formatDate(iso: string, options?: Intl.DateTimeFormatOptions): string {
  return new Date(iso).toLocaleString(current, options ?? { day: "numeric", month: "short", year: "numeric" });
}

/** A moment, always with its time zone named (GHE-16 TC40): on the night the clocks go back "01:30"
 *  happens twice, and a doctor and patient may be in different zones, so a bare time is ambiguous. */
export function formatWhen(at: string | number | Date): string {
  return new Date(at).toLocaleString(current, {
    day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZoneName: "short",
  });
}

/** A time of day alone, with its zone named, for the same reason as formatWhen. */
export function formatClock(at: string | number | Date): string {
  return new Date(at).toLocaleTimeString(current, { hour: "2-digit", minute: "2-digit", timeZoneName: "short" });
}

export function formatNumber(value: number, options?: Intl.NumberFormatOptions): string {
  return new Intl.NumberFormat(current, options).format(value);
}

/** A lookup table written with catalogue keys, read as words in the chosen language. A table at the
 *  top of a file is built before the language is chosen, so it holds keys and this turns each into
 *  words when it is READ: `const STATE = translated({ open: { text: "plat.x.open", kind: "ok" } })`
 *  then `STATE.open.text` is the wording. Any string that is not a catalogue key (a code, a colour
 *  name) comes back unchanged; nested objects and arrays are read the same way. */
export function translated<T extends object>(table: T): T {
  return new Proxy(table, {
    get(target, prop, receiver) {
      const value: unknown = Reflect.get(target, prop, receiver);
      if (typeof value === "string" && value in en) return t(value as MessageKey);
      if (value !== null && typeof value === "object") return translated(value);
      return value;
    },
  });
}
