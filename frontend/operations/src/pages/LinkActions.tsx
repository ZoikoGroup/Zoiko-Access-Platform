import { t } from "@shared/i18n";
import { type LinkAction, LinkPage as SharedLinkPage } from "@shared/LinkActions";
import { resetPassword, verifyEmail } from "../api";

export { clearLink, readLinkAction, type LinkAction } from "@shared/LinkActions";

/** The page a person lands on after clicking a link in an email. */
export function LinkPage({ link, onDone }: { link: LinkAction; onDone: () => void }) {
  return <SharedLinkPage link={link} onDone={onDone} copy={{
    headline: t("ops.link.headline"),
    points: [t("ops.auth.point1"), t("ops.auth.point2"), t("ops.auth.point3")],
    verifyEmail,
    resetPassword,
  }} />;
}
