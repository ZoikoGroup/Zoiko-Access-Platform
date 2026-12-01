// The menu from the design. `live` pages show real backend data today; the others are honest
// placeholders that say which backend step they wait for.
import { t } from "@shared/i18n";

export type PageId =
  | "dashboard" | "patients" | "providers" | "organizations" | "team" | "services" | "appointments"
  | "waitlist" | "family" | "referrals" | "workflows" | "messages" | "billing" | "compliance" | "reports"
  | "integrations" | "ai" | "settings" | "rights" | "engine" | "exchange" | "matches" | "retention" | "partner-systems" | "claims" | "insurance";

export interface NavItem {
  id: PageId;
  label: string;
  icon: string;
  live: boolean;
  waitsFor?: string;
  /** The country-pack capability this screen needs (DEV-383); hidden when the market has it off. */
  capability?: string;
}

export const NAV: NavItem[] = [
  { id: "dashboard", get label() { return t("ops.nav.dashboard"); }, icon: "dashboard", live: true },
  { id: "patients", get label() { return t("ops.nav.patients"); }, icon: "patients", live: true },
  { id: "matches", get label() { return t("ops.nav.matches"); }, icon: "shield", live: true },
  { id: "providers", get label() { return t("ops.nav.providers"); }, icon: "providers", live: true, capability: "provider_directory" },
  { id: "organizations", get label() { return t("ops.nav.organizations"); }, icon: "organizations", live: true },
  { id: "team", get label() { return t("ops.nav.team"); }, icon: "providers", live: true },
  { id: "services", get label() { return t("ops.nav.services"); }, icon: "services", live: true, capability: "provider_directory" },
  { id: "appointments", get label() { return t("ops.nav.appointments"); }, icon: "appointments", live: true, capability: "booking" },
  { id: "waitlist", get label() { return t("ops.nav.waitlist"); }, icon: "appointments", live: true, capability: "waiting_list" },
  { id: "family", get label() { return t("ops.nav.family"); }, icon: "patients", live: true },
  { id: "referrals", get label() { return t("ops.nav.referrals"); }, icon: "referrals", live: true, capability: "referrals" },
  { id: "exchange", get label() { return t("ops.nav.exchange"); }, icon: "referrals", live: true },
  { id: "claims", get label() { return t("ops.nav.claims"); }, icon: "billing", live: true },
  { id: "insurance", get label() { return t("ops.nav.insurance"); }, icon: "shield", live: true },
  { id: "workflows", get label() { return t("ops.nav.workflows"); }, icon: "workflows", live: true },
  { id: "messages", get label() { return t("ops.nav.messages"); }, icon: "messages", live: true, capability: "messaging" },
  { id: "billing", get label() { return t("ops.nav.billing"); }, icon: "billing", live: true },
  { id: "compliance", get label() { return t("ops.nav.compliance"); }, icon: "compliance", live: true },
  { id: "rights", get label() { return t("ops.nav.rights"); }, icon: "compliance", live: true },
  { id: "engine", get label() { return t("ops.nav.engine"); }, icon: "workflows", live: true },
  { id: "reports", get label() { return t("ops.nav.reports"); }, icon: "reports", live: true },
  { id: "integrations", get label() { return t("ops.nav.integrations"); }, icon: "integrations", live: true },
  { id: "partner-systems", get label() { return t("ops.nav.partnerSystems"); }, icon: "integrations", live: true },
  { id: "ai", get label() { return t("ops.nav.ai"); }, icon: "settings", live: true },
  { id: "retention", get label() { return t("ops.nav.retention"); }, icon: "compliance", live: true },
  { id: "settings", get label() { return t("ops.nav.settings"); }, icon: "settings", live: true },
];
