import { useState } from "react";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";
import { TwoStepCard } from "@shared/TwoStep";
import { SecurityCards } from "@shared/Security";
import { changePassword, getEmailStatus, resendVerification, saveProfile, setEmail, twoStepApi, type ProfileRow, securityCall } from "../api";
import { ChangePassword } from "../ChangePassword";
import { ContactNeedsCard } from "../ContactNeedsCard";
import { EmailCard } from "../EmailCard";
import { MessageLanguage } from "./MessageLanguage";
import { Card } from "../ui";
import { LanguagePicker } from "@shared/LanguagePicker";

function One({ row, onSaved }: { row: ProfileRow; onSaved: () => Promise<void> }) {
  const [name, setName] = useState(row.name);
  const [birth, setBirth] = useState(row.birth_date);
  const [phone, setPhone] = useState(row.phone);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(""); setDone(false);
    try { await saveProfile(row.person, { name, birth_date: birth, phone }); await onSaved(); setDone(true); }
    catch (err) {
      setError(err instanceof Error && err.message.includes("Validation")
        ? t("profile.checkDetails")
        : err instanceof Error ? err.message : t("profile.couldNotSave"));
    } finally { setBusy(false); }
  }

  return (
    <form className="profile-form" onSubmit={(e) => void submit(e)}>
      <label>{t("profile.fullName")}
        <input value={name} maxLength={120} onChange={(e) => setName(e.target.value)} required disabled={!row.editable} />
      </label>
      <label>{t("profile.birthDate")}
        <input type="date" value={birth} onChange={(e) => setBirth(e.target.value)} disabled={!row.editable} />
      </label>
      <label>{t("profile.phone")}
        <input value={phone} maxLength={20} onChange={(e) => setPhone(e.target.value)} disabled={!row.editable} />
      </label>
      {error && <div className="error" role="alert">{error}</div>}
      {done && <div className="success" role="status">{t("common.saved")}</div>}
      {row.editable && (
        <div><button className="btn" type="submit" disabled={busy || !name.trim()}>{busy ? t("profile.saving") : t("profile.save")}</button></div>
      )}
    </form>
  );
}

const WHY: Record<string, MessageKey> = {
  withdrawn: "profile.whyWithdrawn",
  check_failed: "profile.whyFailed",
  expired: "profile.whyExpired",
  details_changed: "profile.whyChanged",
};

/** Whether a clinic has checked who this patient is. A patient cannot set this themselves. */
function Identity({ row }: { row: ProfileRow }) {
  const id = row.identity;
  if (!id) return null;
  const why = WHY[id.why_not];
  return (
    <div className="notice" role="status" style={{ marginTop: 12 }}>
      {id.status === "verified"
        ? <><b>{t("profile.verified")}</b> {t("profile.verifiedBy", { clinic: id.clinic || t("profile.yourClinic"), date: id.checked_on ?? "" })}
            {id.valid_until ? t("profile.validUntil", { date: id.valid_until }) : ""}.</>
        : <><b>{t("profile.notVerified")}</b> {t("profile.howToVerify")} {why ? t(why) : ""}</>}
    </div>
  );
}

export function Profile({ profiles, onSaved }: { profiles: ProfileRow[]; onSaved: () => Promise<void> }) {
  return (
    <>
      <div className="hero"><div>
        <h1>{t("profile.title")}</h1>
        <p>{t("profile.lead")}</p>
      </div></div>
      <div className="grid">
        {profiles.length === 0 ? (
          <Card title={t("profile.noRecord")}><div className="empty">{t("profile.noRecordText")}</div></Card>
        ) : profiles.map((row, i) => (
          <Card key={row.person} title={row.own ? t("profile.myDetails") : (row.name || t("profile.familyMember", { n: i }))}>
            <One row={row} onSaved={onSaved} />
            <Identity row={row} />
            <ContactNeedsCard person={row.person} editable={row.editable} />
          </Card>
        ))}
        <EmailCard load={getEmailStatus} onSave={setEmail} onResend={resendVerification} />
        <Card title={t("sh.lang.label")}><LanguagePicker /></Card>
        <ChangePassword onChange={changePassword} />
        <TwoStepCard api={twoStepApi} />
        <MessageLanguage />
        <SecurityCards call={securityCall} />
      </div>
    </>
  );
}
