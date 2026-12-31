// The platform console menu. `live` screens show real backend data; the rest say what they wait for.
import { t } from "@shared/i18n";

export type PageId = "overview" | "customers" | "partnerchecks" | "purposes" | "incidents" | "inquiries" | "hazards" | "releases" | "packs" | "connectors" | "codemaps" | "safetyholds" | "attempts" | "egress" | "transfers" | "telemetry" | "controlplane" | "aggregates" | "recovery" | "aipermits" | "responsibilities" | "templates" | "support" | "levels" | "readiness" | "matrix" | "settings" | "account";

export interface NavItem {
  id: PageId;
  label: string;
  icon: string;
  live: boolean;
  waitsFor?: string;
}

export const NAV: NavItem[] = [
  { id: "overview", get label() { return t("part.nav.home"); }, icon: "dashboard", live: true },
  { id: "customers", get label() { return t("plat.app.customers"); }, icon: "organizations", live: true },
  { id: "partnerchecks", get label() { return t("plat.partnerChecks.partnerChecks"); }, icon: "integrations", live: true },
  { id: "purposes", get label() { return t("plat.purposes.intendedPurposes"); }, icon: "shield", live: true },
  { id: "incidents", get label() { return t("plat.incidents.incidents"); }, icon: "shield", live: true },
  { id: "inquiries", get label() { return t("plat.inquiries.title"); }, icon: "messages", live: true },
  { id: "hazards", get label() { return t("plat.hazards.hazards"); }, icon: "shield", live: true },
  { id: "releases", get label() { return t("plat.releases.releases"); }, icon: "integrations", live: true },
  { id: "matrix", get label() { return t("plat.matrix.requirementsMatrix"); }, icon: "reports", live: true },
  { id: "readiness", get label() { return t("plat.readiness.goLiveReadiness"); }, icon: "shield", live: true },
  { id: "levels", get label() { return t("plat.serviceLevels.serviceLevels"); }, icon: "dashboard", live: true },
  { id: "packs", get label() { return t("plat.packs.countryPacks"); }, icon: "compliance", live: true },
  { id: "connectors", get label() { return t("plat.connectors.partnerSystems"); }, icon: "integrations", live: true },
  { id: "codemaps", get label() { return t("plat.codeMaps.codeMapping"); }, icon: "integrations", live: true },
  { id: "safetyholds", get label() { return t("plat.safetyHolds.title"); }, icon: "shield", live: true },
  { id: "attempts", get label() { return t("plat.deliveryAttempts.deliveryAttempts"); }, icon: "integrations", live: true },
  { id: "egress", get label() { return t("plat.egress.outgoingAddresses"); }, icon: "integrations", live: true },
  { id: "transfers", get label() { return t("plat.transfers.title"); }, icon: "compliance", live: true },
  { id: "telemetry", get label() { return t("plat.telemetry.title"); }, icon: "shield", live: true },
  { id: "controlplane", get label() { return t("plat.cp.title"); }, icon: "shield", live: true },
  { id: "aggregates", get label() { return t("plat.agg.title"); }, icon: "shield", live: true },
  { id: "recovery", get label() { return t("plat.recovery.title"); }, icon: "shield", live: true },
  { id: "aipermits", get label() { return t("plat.aiPermits.aiPermits"); }, icon: "integrations", live: true },
  { id: "responsibilities", get label() { return t("plat.responsibilities.whoDoesWhat"); }, icon: "integrations", live: true },
  { id: "templates", get label() { return t("plat.templates.messageTemplates"); }, icon: "messages", live: true },
  { id: "support", get label() { return t("plat.supportAccess.supportAccess"); }, icon: "shield", live: true },
  { id: "settings", get label() { return t("plat.settings.settings"); }, icon: "settings", live: true },
  { id: "account", get label() { return t("account.title"); }, icon: "settings", live: true },
];
