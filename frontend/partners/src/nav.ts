// The partner app menu. Which items a person sees depends on the kind of login they hold, because
// the server decides what each role may reach; the menu only hides what would be refused.
export type PageId = "home" | "services" | "team" | "programme" | "plans" | "requests" | "claims" | "keys" | "webhooks" | "documents" | "sandbox" | "account" | "authorizations" | "certification";

export interface NavItem {
  id: PageId;
  label: string;
  icon: string;
  live: boolean;
  waitsFor?: string;
  areas?: string[];        // shown only to these kinds of login (default: all)
}

export const NAV: NavItem[] = [
  { id: "home", label: "Overview", icon: "dashboard", live: true },
  { id: "services", label: "My services", icon: "services", live: true, areas: ["partner"] },
  { id: "requests", label: "Incoming requests", icon: "referrals", live: true, areas: ["partner"] },
  { id: "programme", label: "Programme", icon: "reports", live: true, areas: ["employer"] },
  { id: "plans", label: "Plans and members", icon: "services", live: true, areas: ["payer"] },
  { id: "claims", label: "Claims", icon: "reports", live: true, areas: ["payer"] },
  { id: "authorizations", label: "Authorizations", icon: "compliance", live: true, areas: ["payer"] },
  { id: "keys", label: "API keys", icon: "integrations", live: true, areas: ["developer"] },
  { id: "webhooks", label: "Webhooks", icon: "referrals", live: true, areas: ["developer"] },
  { id: "documents", label: "API documents", icon: "reports", live: true, areas: ["developer"] },
  { id: "sandbox", label: "Sandbox", icon: "integrations", live: true, areas: ["developer"] },
  { id: "certification", label: "Certification", icon: "compliance", live: true, areas: ["developer"] },
  { id: "team", label: "My team", icon: "patients", live: true },
  { id: "account", label: "My account", icon: "settings", live: true },
];

export const navFor = (area: string): NavItem[] => NAV.filter((n) => !n.areas || n.areas.includes(area));

/** A home-care partner (R09, and no lab or pharmacy role) has no overview dashboard: they open on
 *  "My tasks", their visit requests, because that is the one thing they come here to do. */
export const isHomeCareOnly = (area: string, roles: string[]): boolean =>
  area === "partner" && roles.includes("R09") && !roles.includes("R05") && !roles.includes("R06");

export const menuFor = (area: string, roles: string[]): NavItem[] => {
  const items = navFor(area);
  if (!isHomeCareOnly(area, roles)) return items;
  const tasks = items.find((n) => n.id === "requests");
  if (!tasks) return items;
  return [{ ...tasks, label: "My tasks" }, ...items.filter((n) => n.id !== "home" && n.id !== "requests")];
};
