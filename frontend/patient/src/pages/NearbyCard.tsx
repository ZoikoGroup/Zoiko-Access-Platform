import { useCallback, useEffect, useRef, useState } from "react";
import { t } from "@shared/i18n";
import { getNearby, type Near, type NearbyPlace } from "../api";
import { whenLabel } from "../format";
import { Card } from "../ui";

/** "Care near you" on the patient's home page (DEV-893).

 Privacy, in order:
 1. Nothing is asked until the patient presses the button; then OUR notice says why and what is
    kept, and only "Allow" lets the browser ask its own permission question.
 2. The exact position stays on this device: it draws "you" on the map and the distances in the
    list. The server is sent the position rounded to about 1 km, uses it for one answer and keeps
    nothing.
 3. "Allow" is remembered on this device only (so the card fills itself next time while the
    browser still permits it); "Stop using my location" forgets it. */

const CHOICE_KEY = "zoiko.nearby";
const RADII = [2, 5, 10, 25] as const;
const SIZE = 300;            // the map is a square, drawn: no map tiles, so no outside service
const CLEAR = 30;            // pixels kept free around "you"

type State = "idle" | "locating" | "ready" | "denied" | "unsupported" | "failed";

const remembered = () => { try { return localStorage.getItem(CHOICE_KEY) === "on"; } catch { return false; } };
const remember = (on: boolean) => {
  try { if (on) localStorage.setItem(CHOICE_KEY, "on"); else localStorage.removeItem(CHOICE_KEY); } catch { /* blocked */ }
};

/** Kilometres east and north of `from`: good enough for a few tens of kilometres. */
function offsetKm(from: Near, lat: number, lng: number): { x: number; y: number } {
  return {
    x: (lng - from.lng) * 111.32 * Math.cos((from.lat * Math.PI) / 180),
    y: (lat - from.lat) * 110.57,
  };
}

const kmLabel = (km: number) => (km < 1 ? t("nearby.metres", { n: Math.max(50, Math.round(km * 20) * 50) })
  : t("nearby.km", { n: Number.isInteger(km) ? String(km) : km.toFixed(1) }));

function NearbyMap({ me, places, radius, active, onPick }: {
  me: Near; places: NearbyPlace[]; radius: number; active: string; onPick: (id: string) => void;
}) {
  const half = SIZE / 2;
  const scale = (half - 18) / radius;           // the outer ring is the chosen distance
  return (
    <svg className="nearby-map" viewBox={`0 0 ${SIZE} ${SIZE}`} role="img"
      aria-label={t("nearby.mapLabel", { count: places.length, km: radius })}>
      <rect x="0" y="0" width={SIZE} height={SIZE} rx="12" className="nearby-ground" />
      {[radius / 2, radius].map((r) => (
        <g key={r}>
          <circle cx={half} cy={half} r={r * scale} className="nearby-ring" />
          <text x={half + 4} y={half - r * scale + 12} className="nearby-ring-label">{kmLabel(r)}</text>
        </g>
      ))}
      <text x={SIZE - 16} y={20} className="nearby-north" textAnchor="middle">N</text>
      {places.map((p, i) => {
        const { x, y } = offsetKm(me, p.latitude, p.longitude);
        const len = Math.hypot(x, y);
        const k = len > radius ? radius / len : 1;  // a site just outside the rounded search: on the edge
        let px = x * k * scale, py = -y * k * scale;
        const d = Math.hypot(px, py);
        if (d < CLEAR) {                            // right next to "you": just outside the marker
          const [ux, uy] = d > 0 ? [px / d, py / d] : [Math.SQRT1_2, -Math.SQRT1_2];
          px = ux * CLEAR; py = uy * CLEAR;
        }
        const cx = half + px, cy = half + py;
        return (
          <g key={p.id} className={`nearby-pin${active === p.id ? " on" : ""}`} onClick={() => onPick(p.id)}>
            <circle cx={cx} cy={cy} r="11" />
            <text x={cx} y={cy + 4} textAnchor="middle">{i + 1}</text>
          </g>
        );
      })}
      <circle cx={half} cy={half} r="16" className="nearby-me-halo" />
      <circle cx={half} cy={half} r="7" className="nearby-me" />
      <text x={half} y={half + 28} textAnchor="middle" className="nearby-me-label">{t("nearby.you")}</text>
    </svg>
  );
}

export function NearbyCard({ onBook }: { onBook: (serviceId: string) => void }) {
  const [state, setState] = useState<State>("idle");
  const [me, setMe] = useState<Near | null>(null);
  const [radius, setRadius] = useState<number>(10);
  const [places, setPlaces] = useState<NearbyPlace[] | null>(null);
  const [active, setActive] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);

  const locate = useCallback(() => {
    if (!("geolocation" in navigator)) { setState("unsupported"); return; }
    setState("locating");
    navigator.geolocation.getCurrentPosition(
      (pos) => { setMe({ lat: pos.coords.latitude, lng: pos.coords.longitude }); setState("ready"); },
      () => { setState("denied"); },
      { enableHighAccuracy: true, timeout: 15000, maximumAge: 60000 },
    );
  }, []);

  // Allowed before on this device, and the browser still permits it: fill the card straight away.
  useEffect(() => {
    if (!remembered() || !navigator.permissions?.query) return;
    navigator.permissions.query({ name: "geolocation" as PermissionName })
      .then((s) => { if (s.state === "granted") locate(); })
      .catch(() => { /* the patient can still press the button */ });
  }, [locate]);

  useEffect(() => {
    if (!me) return;
    let current = true;
    setPlaces(null);
    getNearby(me, radius)
      .then((r) => { if (current) setPlaces(r.places); })
      .catch(() => { if (current) setState("failed"); });
    return () => { current = false; };
  }, [me, radius]);

  const ask = () => { if (dialog.current?.showModal) dialog.current.showModal(); else { remember(true); locate(); } };
  const allow = () => { dialog.current?.close(); remember(true); locate(); };
  const stop = () => { remember(false); setMe(null); setPlaces(null); setActive(""); setState("idle"); };

  const distance = (p: NearbyPlace) => {
    if (!me) return p.distance_km;
    const { x, y } = offsetKm(me, p.latitude, p.longitude);
    return Math.hypot(x, y);
  };
  const sorted = places ? [...places].sort((a, b) => distance(a) - distance(b)) : null;

  return (
    <Card className="nearby" title={t("nearby.title")} sub={t("nearby.sub")}
      action={state === "ready" ? <button className="btn ghost" onClick={stop}>{t("nearby.stop")}</button> : undefined}>
      <dialog ref={dialog} className="nearby-ask" aria-labelledby="nearby-ask-title">
        <h2 id="nearby-ask-title">{t("nearby.ask.title")}</h2>
        <p>{t("nearby.ask.why")}</p>
        <ul>
          <li>{t("nearby.ask.device")}</li>
          <li>{t("nearby.ask.rounded")}</li>
          <li>{t("nearby.ask.never")}</li>
          <li>{t("nearby.ask.stop")}</li>
        </ul>
        <p className="fine-print">{t("nearby.ask.browser")}</p>
        <div className="row-actions">
          <button className="btn" onClick={allow}>{t("nearby.ask.allow")}</button>
          <button className="btn ghost" onClick={() => dialog.current?.close()}>{t("nearby.ask.notNow")}</button>
        </div>
      </dialog>

      {state === "idle" && (
        <div className="empty">
          <p>{t("nearby.intro")}</p>
          <button className="btn" onClick={ask}>{t("nearby.show")}</button>
        </div>
      )}
      {state === "locating" && <div className="empty" role="status">{t("nearby.locating")}</div>}
      {state === "denied" && (
        <div className="notice" role="alert">{t("nearby.denied")} <button className="btn ghost" onClick={ask}>{t("nearby.tryAgain")}</button></div>
      )}
      {state === "unsupported" && <div className="notice" role="alert">{t("find.locationUnsupported")}</div>}
      {state === "failed" && (
        <div className="error" role="alert">{t("nearby.failed")} <button className="btn ghost" onClick={() => { setState("ready"); setMe(me ? { ...me } : null); }}>{t("nearby.tryAgain")}</button></div>
      )}

      {state === "ready" && me && (
        <>
          <div className="nearby-controls">
            <label htmlFor="nearby-radius">{t("nearby.within")}</label>
            <select id="nearby-radius" className="field" value={radius} onChange={(e) => setRadius(Number(e.target.value))}>
              {RADII.map((r) => <option key={r} value={r}>{t("nearby.km", { n: r })}</option>)}
            </select>
            <small className="fine-print">{t("nearby.ownClinic")}</small>
          </div>
          {sorted === null ? <div className="empty" role="status">{t("common.loading")}</div> : (
            <div className="nearby-body">
              <NearbyMap me={me} places={sorted} radius={radius} active={active} onPick={setActive} />
              {sorted.length === 0 ? <div className="empty">{t("nearby.none", { km: radius })}</div> : (
                <ol className="nearby-list">
                  {sorted.map((p, i) => (
                    <li key={p.id} className={active === p.id ? "on" : ""} onMouseEnter={() => setActive(p.id)}>
                      <div className="nearby-head">
                        <span className="nearby-num" aria-hidden="true">{i + 1}</span>
                        <div>
                          <b>{p.name}</b>
                          <small>{p.organization.name}{p.address ? ` - ${p.address}` : ""}</small>
                        </div>
                        <span className="nearby-dist">{t("nearby.away", { distance: kmLabel(distance(p)) })}</span>
                      </div>
                      {p.services.length === 0 ? <small className="fine-print">{t("nearby.noTimes")}</small> : (
                        <ul className="nearby-services">
                          {p.services.map((s) => (
                            <li key={s.id}>
                              <span><b>{s.name}</b> <small>{t("nearby.next", { when: whenLabel(s.next_slot_local, s.next_slot_zone) })}</small></span>
                              <button className="btn" onClick={() => onBook(s.id)}
                                aria-label={t("nearby.bookAt", { service: s.name, place: p.name })}>{t("dashboard.tile.book")}</button>
                            </li>
                          ))}
                        </ul>
                      )}
                      {p.phone && <small><a href={`tel:${p.phone}`}>{t("nearby.call", { phone: p.phone })}</a></small>}
                    </li>
                  ))}
                </ol>
              )}
            </div>
          )}
        </>
      )}
    </Card>
  );
}
