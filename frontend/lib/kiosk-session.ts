export const kioskSessionKey = "fq:attendance:kiosk";
export const kioskLogoutKey = "fq:attendance:kiosk-return";
export function kioskTarget(state: unknown) {
  if (typeof state !== "object" || state === null || !("kioskStore" in state))
    return null;
  const store = state.kioskStore;
  return typeof store === "string" && /^[a-zA-Z0-9_-]{1,100}$/.test(store)
    ? store
    : null;
}

export function takeKioskReturn() {
  try {
    const store = kioskTarget({
      kioskStore: sessionStorage.getItem(kioskLogoutKey),
    });
    sessionStorage.removeItem(kioskLogoutKey);
    return store;
  } catch {
    return null;
  }
}
