import { t } from "./i18n";
import { useEffect, useState } from "react";
import { ChangePassword } from "./ChangePassword";
import { EmailCard, type EmailStatus } from "./EmailCard";
import { NameCard } from "./NameCard";
import { SecurityCards, type SecurityCall } from "./Security";
import { TwoStepCard } from "./TwoStep";
import type { TwoStepApi } from "./twoStepApi";
import { Card, Pill } from "./ui";
import { LanguagePicker } from "./LanguagePicker";

export interface NameCheckInfo {
  state: "none" | "verified" | "name_changed" | "withdrawn";
  basis_text?: string; checked_on?: string; reason?: string;
}

/** Whether the clinic has checked the name this person is shown by (patients see a "Name checked" mark). */
function NameCheckCard({ load }: { load: () => Promise<NameCheckInfo> }) {
  const [info, setInfo] = useState<NameCheckInfo | null>(null);
  useEffect(() => { void load().then(setInfo).catch(() => setInfo(null)); }, [load]);
  if (!info) return null;
  const words: Record<NameCheckInfo["state"], string> = {
    none: t("account.nameNone"),
    verified: t("account.nameVerified", { basis: info.basis_text ?? "", date: info.checked_on ?? "" }),
    name_changed: t("account.nameChanged"),
    withdrawn: t("account.nameWithdrawn", { reason: info.reason ? `: ${info.reason}` : "" }),
  };
  return (
    <Card title={t("account.isNameChecked")}>
      <p><Pill kind={info.state === "verified" ? "ok" : info.state === "none" ? "info" : "warn"}>
        {info.state === "verified" ? t("account.nameChecked") : info.state === "none" ? t("account.notChecked") : info.state === "name_changed" ? t("account.checkEnded") : t("account.checkWithdrawn")}
      </Pill></p>
      <p>{words[info.state]}</p>
    </Card>
  );
}

/** "My account" for the apps that have no profile page of their own: who is signed in, and the
 *  change-password form. Nothing here is read from the server: it is what the sign-in returned. */
export function Account({ login, tenantName, roles, onChangePassword, name, email, nameCheck, twoStep, security }: {
  login: string; tenantName: string; roles: string[];
  /** Optional: the state of the clinic's check of this person's name (doctors only). */
  nameCheck?: () => Promise<NameCheckInfo>;
  /** Optional: two-step sign-in for staff logins (DEV-380). */
  twoStep?: TwoStepApi;
  onChangePassword: (current: string, next: string) => Promise<void>;
  security?: SecurityCall;                 // outside sign-ins linked to this login
  name: {
    load: () => Promise<string>;
    onSave: (name: string) => Promise<string>;
    onClear: () => Promise<void>;
  };
  email: {
    load: () => Promise<EmailStatus>;
    onSave: (email: string, password: string) => Promise<EmailStatus & { sent: boolean }>;
    onResend: () => Promise<"sent" | "wait">;
  };
}) {
  return (
    <>
      <div className="hero"><div>
        <h1>{t("account.title")}</h1>
        <p>{t("account.lead")}</p>
      </div></div>
      <div className="grid">
        <Card title={t("account.signedInAs")}>
          <p><b>{login}</b></p>
          <p>Organization: {tenantName}</p>
          <p>Roles: {roles.length ? roles.join(", ") : "none"}</p>
          <LanguagePicker />
        </Card>
        <NameCard {...name} />
        {nameCheck && <NameCheckCard load={nameCheck} />}
        <EmailCard {...email} />
        <ChangePassword onChange={onChangePassword} />
        {twoStep && <TwoStepCard api={twoStep} />}
        {security && <SecurityCards call={security} />}
      </div>
    </>
  );
}
