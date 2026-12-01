import { type LinkAction, LinkPage as SharedLinkPage } from "@shared/LinkActions";
import { t } from "@shared/i18n";
import { resetPassword, verifyEmail } from "../api";

export { clearLink, readLinkAction, type LinkAction } from "@shared/LinkActions";

/** The page a person lands on after clicking a link in an email. The words are looked up when shown. */
export function LinkPage({ link, onDone }: { link: LinkAction; onDone: () => void }) {
  const copy = {
    headline: `${t("clin.in.headline")} ${t("clin.in.accent")}`,
    points: [t("clin.in.point1"), t("clin.in.point2"), t("clin.in.point3")],
    verifyEmail,
    resetPassword,
  };
  return <SharedLinkPage link={link} onDone={onDone} copy={copy} />;
}
