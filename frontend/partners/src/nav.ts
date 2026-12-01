// The partner app menu. Which items a person sees depends on the kind of login they hold, because
// the server decides what each role may reach; the menu only hides what would be refused.
// Each label is looked up in the catalogue when it is shown, so a change of language shows at once.
import { t } from "@shared/i18n";

export type PageId = "home" | "services" | "team" | "programme" | "plans" | "requests" | "claims" | "keys" | "webhooks" | "documents" | "sandbox" | "account";

export interface NavItem {
  id: PageId;
  label: string;
  icon: string;
  live: boolean;
  waitsFor?: string;
  areas?: string[];        // shown only to these kinds of login (default: all)
}

export const NAV: NavItem[] = [
  { id: "home", get label() { return t("part.nav.home"); }, icon: "dashboard", live: true },
  { id: "services", get label() { return t("part.nav.services"); }, icon: "services", live: true, areas: ["partner"] },
  { id: "requests", get label() { return t("part.nav.requests"); }, icon: "referrals", live: true, areas: ["partner"] },
  { id: "programme", get label() { return t("part.nav.programme"); }, icon: "reports", live: true, areas: ["employer"] },
  { id: "plans", get label() { return t("part.nav.plans"); }, icon: "services", live: true, areas: ["payer"] },
  { id: "claims", get label() { return t("part.nav.claims"); }, icon: "reports", live: true, areas: ["payer"] },
  { id: "keys", get label() { return t("part.nav.keys"); }, icon: "integrations", live: true, areas: ["developer"] },
  { id: "webhooks", get label() { return t("part.nav.webhooks"); }, icon: "referrals", live: true, areas: ["developer"] },
  { id: "documents", get label() { return t("part.nav.documents"); }, icon: "reports", live: true, areas: ["developer"] },
  { id: "sandbox", get label() { return t("part.nav.sandbox"); }, icon: "integrations", live: true, areas: ["developer"] },
  { id: "team", get label() { return t("part.nav.team"); }, icon: "patients", live: true },
  { id: "account", get label() { return t("clin.nav.account"); }, icon: "settings", live: true },
];

export const navFor = (area: string): NavItem[] => NAV.filter((n) => !n.areas || n.areas.includes(area));
