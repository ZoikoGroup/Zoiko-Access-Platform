// The doctor app menu. `live` screens show real backend data; the rest say what they wait for.
// Each label is looked up in the catalogue when it is shown, so a change of language shows at once.
import { t } from "@shared/i18n";

export type PageId = "schedule" | "patients" | "notes" | "referrals" | "messages" | "results" | "account";

export interface NavItem {
  id: PageId;
  label: string;
  icon: string;
  live: boolean;
  waitsFor?: string;
  capability?: string;
}

export const NAV: NavItem[] = [
  { id: "schedule", get label() { return t("clin.nav.schedule"); }, icon: "appointments", live: true, capability: "booking" },
  { id: "patients", get label() { return t("clin.nav.patients"); }, icon: "patients", live: true },
  { id: "notes", get label() { return t("clin.nav.notes"); }, icon: "services", live: true },
  { id: "referrals", get label() { return t("clin.nav.referrals"); }, icon: "referrals", live: true, capability: "referrals" },
  { id: "results", get label() { return t("clin.nav.results"); }, icon: "services", live: true },
  { id: "messages", get label() { return t("clin.nav.messages"); }, icon: "messages", live: true, capability: "messaging" },
  { id: "account", get label() { return t("clin.nav.account"); }, icon: "settings", live: true },
];
