import { useState } from "react";
import { ApiError, addCustomer } from "../api";
import { Card } from "../ui";

import { t } from "@shared/i18n";
/** Support adds a customer. The administrator is only told by email: nothing about them is shown here. */
export function AddCustomer({ onAdded }: { onAdded: () => Promise<void> }) {
  const [customer, setCustomer] = useState("");
  const [site, setSite] = useState("");
  const [email, setEmail] = useState("");
  const [kind, setKind] = useState("provider");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [done, setDone] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(""); setDone("");
    try {
      const made = await addCustomer({ customer, site, admin_email: email, kind });
      setDone(t("plat.addCustomer.nameWasAddedAn", { name: made.customer.name }));
      setCustomer(""); setSite(""); setEmail("");
      await onAdded();
    } catch (err) {
      const code = err instanceof ApiError ? err.code : "";
      setError(code === "CONFLICT_VERSION" ? t("plat.addCustomer.aCustomerWithThat")
        : code === "VALIDATION_FAILED" ? t("plat.addCustomer.checkTheThreeFields")
        : code === "POLICY_DENIED" ? t("plat.addCustomer.yourAccountMayNot")
        : err instanceof Error ? err.message : t("plat.addCustomer.couldNotAddThe"));
    } finally { setBusy(false); }
  }

  return (
    <Card title={t("plat.addCustomer.addACustomer")} sub={t("plat.addCustomer.createsTheOrganizationIts")}>
      <form className="add-form" onSubmit={(e) => void submit(e)}>
        <label>{t("plat.addCustomer.kindOfCustomer")}<select value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="provider">{t("plat.addCustomer.clinicOrHospitalAdministrator")}</option>
            <option value="lab">{t("plat.addCustomer.laboratoryOrImagingPartner")}</option>
            <option value="pharmacy">{t("plat.addCustomer.pharmacyPartner")}</option>
            <option value="homecare">{t("plat.addCustomer.homeCarePartner")}</option>
            <option value="payer">{t("plat.addCustomer.payerOrInsurer")}</option>
            <option value="employer">{t("plat.addCustomer.employerSponsor")}</option>
            <option value="developer">{t("plat.addCustomer.integrationPartnerDeveloper")}</option>
          </select>
        </label>
        <label>{t("plat.addCustomer.customerNameWhatThey")}<input value={customer} maxLength={120} onChange={(e) => setCustomer(e.target.value)} required />
        </label>
        <label>{t("plat.addCustomer.firstSiteClinicOr")}<input value={site} maxLength={120} onChange={(e) => setSite(e.target.value)} required />
        </label>
        <label>{t("plat.addCustomer.firstUserSEmail")}<input type="email" value={email} onChange={(e) => setEmail(e.target.value)} required autoComplete="off" />
        </label>
        {error && <div className="error" role="alert">{error}</div>}
        {done && <div className="success" role="status">{done}</div>}
        <div><button className="btn" type="submit" disabled={busy || !customer.trim() || !site.trim() || !email.trim()}>
          {busy ? t("part.adding") : t("plat.addCustomer.addCustomer")}
        </button></div>
      </form>
    </Card>
  );
}
