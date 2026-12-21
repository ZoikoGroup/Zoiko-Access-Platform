// The doctor app menu. `live` screens show real backend data; the rest say what they wait for.
export type PageId = "schedule" | "times" | "patients" | "notes" | "referrals" | "messages" | "results" | "credentials" | "handoffs" | "medicines" | "careplans" | "emergency" | "account";

export interface NavItem {
  id: PageId;
  label: string;
  icon: string;
  live: boolean;
  waitsFor?: string;
  capability?: string;
}

export const NAV: NavItem[] = [
  { id: "schedule", label: "My schedule", icon: "appointments", live: true, capability: "booking" },
  { id: "times", label: "My free times", icon: "appointments", live: true, capability: "booking" },
  { id: "patients", label: "My patients", icon: "patients", live: true },
  { id: "notes", label: "Notes", icon: "services", live: true },
  { id: "referrals", label: "Referrals", icon: "referrals", live: true, capability: "referrals" },
  { id: "results", label: "Orders & results", icon: "services", live: true },
  { id: "messages", label: "Messages", icon: "messages", live: true, capability: "messaging" },
  { id: "handoffs", label: "Handoffs", icon: "referrals", live: true },
  { id: "medicines", label: "Medicines", icon: "services", live: true },
  { id: "careplans", label: "Care plans", icon: "patients", live: true },
  { id: "emergency", label: "Emergency access", icon: "shield", live: true },
  { id: "credentials", label: "My qualifications", icon: "services", live: true },
  { id: "account", label: "My account", icon: "settings", live: true },
];
