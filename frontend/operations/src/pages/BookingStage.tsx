import { useEffect, useState } from "react";
import { StageList } from "@shared/StageList";
import { getBookingIntent, getBookingStages, getProviderStage, type BookingIntent, type ProviderStage } from "../api";
import { Pill } from "../ui";
import { t } from "@shared/i18n";
import type { MessageKey } from "@shared/locales/en";

const PROVIDER: Record<string, MessageKey> = {
  awaiting_provider: "ops.stage.awaiting", refused: "ops.stage.refused",
  confirmed: "ops.stage.confirmed", cancelled: "ops.stage.cancelled", requested: "ops.stage.requested",
};
const words = (code: string) => code.toLowerCase().replace(/_/g, " ");

/** Where one appointment stands: its standard booking stage, who confirmed it, and what its
 * clinic's booking system has said (if it was ever asked). */
export function BookingStage({ id }: { id: string }) {
  const [data, setData] = useState<{ intent: BookingIntent; stage: ProviderStage | null } | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true;
    Promise.all([getBookingIntent(id), getProviderStage(id)])
      .then(([intent, stage]) => { if (live) setData({ intent, stage }); })
      .catch((e: unknown) => { if (live) setError(e instanceof Error ? e.message : t("ops.stage.couldNotLoad")); });
    return () => { live = false; };
  }, [id]);
  if (error) return <div className="error" role="alert">{error}</div>;
  if (!data) return <div className="empty">{t("common.loading")}</div>;
  const { intent, stage } = data;
  return (
    <div className="appt">
      <div className="info">
        <b>{intent.label} <Pill kind={intent.final ? "info" : "warn"}>{intent.final ? t("ops.stage.final") : t("ops.stage.open")}</Pill></b>
        <small>{intent.source_confirmation
          ? t("ops.stage.confirmedBy", { who: intent.source_confirmation.by === "booking_system" ? t("ops.stage.theSystem") : t("ops.stage.theClinic") })
          : t("ops.stage.notConfirmed")}</small>
        <small>{stage
          ? t("ops.stage.system", { stage: PROVIDER[stage.stage] ? t(PROVIDER[stage.stage]) : words(stage.stage), latest: stage.operation ? ` ${t("ops.stage.latest", { op: words(stage.operation) })}` : "" })
          : t("ops.stage.notAsked")}</small>
        {intent.next.length > 0 && <small>{t("ops.stage.next", { what: intent.next.map(words).join(", ") })}</small>}
      </div>
      <StageList label={t("ops.stage.thisAppointment")} load={() => getBookingStages(id)} />
    </div>
  );
}
