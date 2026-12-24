import { t } from "./i18n";

/** The customer requires outside sign-in for staff (DEV-861): the password was right, but this
 *  login must use the organization's provider. The message to show, or null for any other answer. */
export function ssoRequiredMessage(body: { code?: string; fields?: string[] } | null | undefined): string | null {
  return body?.code === "POLICY_DENIED" && Array.isArray(body.fields) && body.fields.includes("sso_required")
    ? t("sh.auth.ssoRequired") : null;
}
