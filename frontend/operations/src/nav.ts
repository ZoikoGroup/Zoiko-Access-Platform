// The menu from the design. `live` pages show real backend data today; the others are honest
// placeholders that say which backend step they wait for.

export type PageId =
  | "dashboard" | "patients" | "providers" | "organizations" | "team" | "services" | "appointments"
  | "waitlist" | "family" | "referrals" | "workflows" | "messages" | "billing" | "ledger" | "money" | "compliance" | "audit" | "reports"
  | "integrations" | "ai" | "settings" | "rights" | "engine" | "exchange" | "matches" | "retention" | "partner-systems" | "claims" | "insurance" | "exceptions";

export interface NavItem {
  id: PageId;
  label: string;
  icon: string;
  live: boolean;
  waitsFor?: string;
  /** The country-pack capability this screen needs (DEV-383); hidden when the market has it off. */
  capability?: string;
  /** When its capability is off the screen stays, to finish work already in flight (AT-20). */
  windDown?: boolean;
  /** Only the clinic's administrator (R13) can open it; a receptionist is not offered it (DEV-793). */
  adminOnly?: boolean;
}

export const NAV: NavItem[] = [
  { id: "dashboard", label: "Dashboard", icon: "dashboard", live: true },
  { id: "patients", label: "Patients", icon: "patients", live: true },
  { id: "matches", label: "Duplicates", icon: "shield", live: true },
  { id: "providers", label: "Providers", icon: "providers", live: true, capability: "provider_directory" },
  { id: "organizations", label: "Organizations", icon: "organizations", live: true },
  { id: "team", label: "Team", icon: "providers", live: true, adminOnly: true },
  { id: "services", label: "Services", icon: "services", live: true, capability: "provider_directory" },
  { id: "appointments", label: "Appointments", icon: "appointments", live: true, capability: "booking", windDown: true },
  { id: "waitlist", label: "Waiting list", icon: "appointments", live: true, capability: "waiting_list" },
  { id: "family", label: "Family requests", icon: "patients", live: true },
  { id: "referrals", label: "Referrals", icon: "referrals", live: true, capability: "referrals" },
  { id: "exchange", label: "Partner requests", icon: "referrals", live: true },
  { id: "claims", label: "Claims", icon: "billing", live: true },
  { id: "insurance", label: "Insurance status", icon: "shield", live: true },
  { id: "workflows", label: "Work queue", icon: "workflows", live: true },
  { id: "messages", label: "Messages", icon: "messages", live: true, capability: "messaging" },
  { id: "billing", label: "Billing", icon: "billing", live: true },
  { id: "ledger", label: "Ledger", icon: "billing", live: true },
  { id: "money", label: "Money", icon: "reports", live: true },
  { id: "compliance", label: "Compliance", icon: "compliance", live: true },
  { id: "audit", label: "Audit trail", icon: "compliance", live: true },
  { id: "rights", label: "Data requests", icon: "compliance", live: true },
  { id: "engine", label: "Workflow engine", icon: "workflows", live: true },
  { id: "reports", label: "Reports", icon: "reports", live: true },
  { id: "exceptions", label: "Exceptions", icon: "shield", live: true },
  { id: "integrations", label: "Integrations", icon: "integrations", live: true, adminOnly: true },
  { id: "partner-systems", label: "Partner systems", icon: "integrations", live: true },
  { id: "ai", label: "AI permits", icon: "settings", live: true, adminOnly: true },
  { id: "retention", label: "Keeping records", icon: "compliance", live: true },
  { id: "settings", label: "Settings", icon: "settings", live: true },
];
