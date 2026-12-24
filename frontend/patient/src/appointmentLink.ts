// The link in an appointment message (DEV-898): /a/<token>. The token grants nothing by itself; it
// is kept for this tab only, the address becomes the Appointments page (so signing in comes back
// there), and once signed in the app asks the server which appointment it names.
const KEY = "zoiko.appointmentLink";
const ADDRESS = /^\/a\/([A-Za-z0-9._-]{20,120})\/?$/;

export function takeAppointmentLink(): string {
  const found = ADDRESS.exec(window.location.pathname);
  try {
    if (found) {
      sessionStorage.setItem(KEY, found[1]);
      window.history.replaceState(null, "", "/portal/patient/appointments");
      return found[1];
    }
    return sessionStorage.getItem(KEY) ?? "";
  } catch {
    return found ? found[1] : "";       // a private window: the link still works in this tab
  }
}

export function dropAppointmentLink(): void {
  try { sessionStorage.removeItem(KEY); } catch { /* nothing kept */ }
}

// The front-desk check-in QR (DEV-901): /c/<code>. Kept the same way until the patient is signed in.
const CHECK_KEY = "zoiko.checkInCode";
const CHECK_ADDRESS = /^\/c\/([A-Za-z0-9_-]{20,80})\/?$/;

export function takeCheckInCode(): string {
  const found = CHECK_ADDRESS.exec(window.location.pathname);
  try {
    if (found) {
      sessionStorage.setItem(CHECK_KEY, found[1]);
      window.history.replaceState(null, "", "/portal/patient/appointments");
      return found[1];
    }
    return sessionStorage.getItem(CHECK_KEY) ?? "";
  } catch {
    return found ? found[1] : "";
  }
}

export function dropCheckInCode(): void {
  try { sessionStorage.removeItem(CHECK_KEY); } catch { /* nothing kept */ }
}
