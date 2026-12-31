import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { NAV, type PageId } from "./nav";
import type { Health } from "./types";
import { QuickSearch } from "./QuickSearch";
import { Icon, Logo } from "./ui";

export function Topbar({ displayName = "", tenantName, login, roles, onSignOut, onGo }: {
  displayName?: string; tenantName: string; login: string; roles: string[]; onSignOut: () => void;
  onGo: (page: PageId, patientQuery?: string) => void;
}) {
  return (
    <header className="topbar">
      <div className="brand">
        <Logo />
        <div>
          <b>Zoiko Access</b>
          <small>{t("ops.brand")}</small>
        </div>
      </div>
      <QuickSearch pages={NAV.filter((n) => n.live && (!n.adminOnly || roles.includes("R13")))} onPage={(id) => onGo(id as PageId)}
        fallback={{ icon: "patients", label: (q) => t("ops.search.findPatient", { query: q }), onChoose: (q) => onGo("patients", q) }} />
      <span className="spacer" />
      <span className="chip" title={t("ops.yourOrg")}><Icon name="organizations" size={16} />{tenantName}</span>
      <div className="user">
        <div className="avatar">{(displayName || login).slice(0, 2).toUpperCase()}</div>
        <div>
          <b title={displayName ? login : undefined}>{displayName || login}</b>
          <small>{roles.join(", ") || t("shell.noRole")}</small>
        </div>
      </div>
      <button className="btn ghost" onClick={onSignOut}>{t("common.signOut")}</button>
    </header>
  );
}

const HEALTH_TEXT: Record<Health, MessageKey> = { ok: "shell.healthOk", down: "shell.healthDown", checking: "shell.healthChecking" };

export function Sidebar({ page, onPage, cell, api, database, off = [], admin = false }: {
  page: PageId; onPage: (id: PageId) => void; cell: string; api: Health; database: Health;
  /** Capabilities the organization's country pack has not switched on: their screens are hidden. */
  off?: string[];
  /** The clinic's administrator (R13): the only one offered the screens marked `adminOnly`. */
  admin?: boolean;
}) {
  return (
    <nav className="sidebar" aria-label="Main">
      {NAV.filter((item) => (admin || !item.adminOnly) && (!item.capability || !off.includes(item.capability) || item.windDown)).map((item) => (
        <button key={item.id} className={`nav-item ${page === item.id ? "active" : ""}`}
          onClick={() => onPage(item.id)} aria-current={page === item.id ? "page" : undefined}>
          <Icon name={item.icon} />
          {item.label}
          {!item.live && <span className="soon">{t("shell.soon")}</span>}
        </button>
      ))}
      <div className="side-foot">
        <div>{t("shell.regionCell")}</div>
        <div className="cell">{cell || "…"}</div>
        <div><i className={`dot ${api}`} />{t("shell.api", { state: t(HEALTH_TEXT[api]) })}</div>
        <div style={{ marginTop: 6 }}><i className={`dot ${database}`} />{t("shell.database", { state: t(HEALTH_TEXT[database]) })}</div>
      </div>
    </nav>
  );
}
