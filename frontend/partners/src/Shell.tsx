import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import type { NavItem, PageId } from "./nav";
import type { Health } from "./types";
import { Icon, Logo } from "./ui";

export function Topbar({ displayName = "", tenantName, login, roles, onSignOut }: {
  displayName?: string; tenantName: string; login: string; roles: string[]; onSignOut: () => void;
}) {
  return (
    <header className="topbar">
      <div className="brand">
        <Logo />
        <div>
          <b>Zoiko Access</b>
          <small>{t("part.brand")}</small>
        </div>
      </div>
      <span className="spacer" />
      <span className="chip" title={t("part.yourOrg")}><Icon name="organizations" size={16} />{tenantName}</span>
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

export function Sidebar({ items, page, onPage, cell, api, database }: {
  items: NavItem[]; page: PageId; onPage: (id: PageId) => void; cell: string; api: Health; database: Health;
}) {
  return (
    <nav className="sidebar" aria-label="Main">
      {items.map((item) => (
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
