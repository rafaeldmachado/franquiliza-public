import Link from "next/link";
import { CalendarRange, ChevronRight, PackageCheck } from "lucide-react";
import { purchaseHref, type PurchaseView } from "@/lib/purchase-location";
import { can, type Store } from "./types";
import s from "./purchases.module.css";

export const purchaseDestinations = [
  { id: "receiving", label: "Conferência de compras", icon: PackageCheck },
  { id: "seasonal", label: "Compras sazonais", icon: CalendarRange },
] as const;

export function purchaseAccess(store: Store | undefined, view: PurchaseView) {
  const destinations =
    view === "purchases"
      ? purchaseDestinations
      : purchaseDestinations.filter(({ id }) => id === view);
  if (destinations.some(({ id }) => can(store, `${id}:read`))) return "allowed";
  if (
    destinations.some(({ id }) =>
      store?.disabled_purchase_permissions?.includes(`${id}:read`),
    )
  ) return "catalog-disabled";
  return "forbidden";
}

export function Purchases({
  store,
  onNavigate,
}: {
  store: Store;
  onNavigate: (view: (typeof purchaseDestinations)[number]["id"]) => void;
}) {
  return (
    <nav className={s.destinations} aria-label="Compras">
      {purchaseDestinations
        .filter(({ id }) => can(store, `${id}:read`))
        .map(({ id, label, icon: Icon }) => (
          <Link
            key={id}
            className={s.destination}
            href={purchaseHref(id, store.id)}
            onNavigate={() => onNavigate(id)}
          >
            <Icon size={18} aria-hidden="true" />
            {label}
            <ChevronRight className={s.arrow} size={16} aria-hidden="true" />
          </Link>
        ))}
    </nav>
  );
}
