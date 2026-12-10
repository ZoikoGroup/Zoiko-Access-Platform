import { t } from "@shared/i18n";
import { type LinkAction, LinkPage as SharedLinkPage } from "@shared/LinkActions";
import { resetPassword, verifyEmail } from "../api";

export { clearLink, readLinkAction, type LinkAction } from "@shared/LinkActions";

/** The page a person lands on after clicking a link in an email: an invitation to join a
 *  partner's team, a password reset, or an email check. */
export function LinkPage({ link, onDone }: { link: LinkAction; onDone: () => void }) {
  return <SharedLinkPage link={link} onDone={onDone} copy={{
    headline: t("part.in.headline"),
    points: [t("part.in.point1"), t("part.in.point2"), t("part.in.point3")],
    verifyEmail,
    resetPassword,
  }} />;
}
