import { useEffect, useState } from "react";
import { getCompleteness, getPlatformForecast, type CompletenessData, type PlatformForecast } from "../api";
import { Card, Pill, Table } from "../ui";

const MISSING: Record<string, string> = {
  country: "no country recorded",
  signed_pack: "no signed, current pack for its country",
  region: "a site without a region",
  opening_hours: "a site without opening hours",
  roles_outside_table: "roles that do not fit this kind of customer",
};
const week = (iso: string) => new Date(`${iso}T00:00:00Z`).toLocaleDateString(undefined, { day: "numeric", month: "short" });

/** What each customer still has to set up (DEV-376), and appointments across every clinic (DEV-375). */
export function SetupAndForecast() {
  const [setup, setSetup] = useState<CompletenessData | null>(null);
  const [ahead, setAhead] = useState<PlatformForecast | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    getCompleteness().then(setSetup).catch((e) => setError(e instanceof Error ? e.message : "Could not load"));
    getPlatformForecast().then(setAhead).catch(() => undefined);
  }, []);
  return (
    <div className="grid">
      <Card title="Customers to finish setting up" sub={setup ? `${setup.complete} of ${setup.customers.length} customers have everything set up. Customer names and counts only.` : "Loading…"}>
        {error && <div className="error" role="alert">{error}</div>}
        {setup && (
          <Table headers={["Customer", "Kind", "Country", "Sites", "Still to do"]} empty="No customer yet."
            rows={setup.customers.map((c) => [
              c.name, c.type.replace(/_/g, " "), c.country || "-", String(c.sites),
              c.missing.length === 0 ? <Pill key="ok" kind="ok">complete</Pill>
                : <span key="m">{c.missing.map((m) => MISSING[m] ?? m).join("; ")}{c.roles_outside_table ? ` (${c.roles_outside_table})` : ""}</span>,
            ])} />
        )}
      </Card>
      {ahead && (
        <Card title="Appointments across every clinic" sub={`Next four weeks: booked so far, and what to expect (the ${ahead.method}). ${ahead.waiting_now} people waiting on waiting lists now.`}>
          <Table headers={["Week of", "Booked so far", "Expect about"]} empty="No weeks."
            rows={ahead.ahead.map((w) => [week(w.week), String(w.booked), String(w.expected)])} />
        </Card>
      )}
    </div>
  );
}
