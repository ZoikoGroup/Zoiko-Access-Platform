import { t } from "@shared/i18n";
import { type LinkAction, LinkPage as SharedLinkPage } from "@shared/LinkActions";
import { resetPassword, verifyEmail } from "../api";

export { clearLink, readLinkAction, type LinkAction } from "@shared/LinkActions";

/** The page a person lands on after clicking a link in an email. */
export function LinkPage({ link, onDone }: { link: LinkAction; onDone: () => void }) {
  return <SharedLinkPage link={link} onDone={onDone} copy={{
    headline: t("plat.link.headline"),
    points: [t("plat.link.point1"), t("plat.link.point2"), t("plat.link.point3")],
    verifyEmail,
    resetPassword,
  }} />;
}
