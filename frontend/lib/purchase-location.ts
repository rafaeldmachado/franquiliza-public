export type PurchaseView = "purchases" | "receiving" | "seasonal";

export function isPurchaseView(view: unknown): view is PurchaseView {
  return view === "purchases" || view === "receiving" || view === "seasonal";
}

export function purchaseHref(view: PurchaseView, storeId?: string | null) {
  const params = new URLSearchParams({ view });
  if (storeId) params.set("store_id", storeId);
  return `/?${params}`;
}

export function purchaseSignInTarget(state: unknown) {
  if (typeof state !== "object" || state === null) return null;
  const { purchaseView, storeId } = state as {
    purchaseView?: unknown;
    storeId?: unknown;
  };
  return isPurchaseView(purchaseView)
    ? purchaseHref(purchaseView, typeof storeId === "string" ? storeId : null)
    : null;
}
