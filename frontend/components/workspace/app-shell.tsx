"use client";
import type { ReactNode } from "react";
import {
  LayoutDashboard,
  ContactRound,
  ListOrdered,
  CalendarDays,
  ShoppingBag,
  ShoppingCart,
  Plug,
  Activity,
  ShieldCheck,
  Users,
  Settings,
} from "lucide-react";
import { UserMenu } from "@/components/arc/user-menu/user-menu";
import { Badge } from "@/components/arc/badge/badge";
import { Workspace as WorkspaceFrame } from "@/components/system/workspace";
import { FilterSelect } from "@/components/system/blocks";
import { auth } from "@/lib/api";
import { isPurchaseView, type PurchaseView } from "@/lib/purchase-location";
import { purchaseAccess, purchaseDestinations } from "./purchases";
import { type Account, type Store, can } from "./types";
export type View =
  | "dashboard"
  | "crm"
  | "queue"
  | "shifts"
  | "catalog"
  | PurchaseView
  | "connections"
  | "integration-health"
  | "admin"
  | "team"
  | "settings";
const navigation = [
  { id: "dashboard", label: "Dashboard", icon: LayoutDashboard },
  { id: "crm", label: "CRM", icon: ContactRound },
  { id: "queue", label: "Lista da vez", icon: ListOrdered },
  { id: "shifts", label: "Escalas e presença", icon: CalendarDays },
  { id: "purchases", label: "Compras", icon: ShoppingCart },
  { id: "catalog", label: "Vitrine digital", icon: ShoppingBag },
  { id: "connections", label: "Integrações", icon: Plug },
  { id: "integration-health", label: "Saúde das integrações", icon: Activity },
  { id: "team", label: "Equipe e acessos", icon: Users },
  { id: "settings", label: "Configurações", icon: Settings },
  { id: "admin", label: "Administração", icon: ShieldCheck },
] as const;
export function availableViews(account: Account, store?: Store): View[] {
  return navigation
    .filter((n) => {
      if (n.id === "purchases")
        return purchaseAccess(store, n.id) !== "forbidden";
      if (n.id === "catalog")
        return can(store, "catalog:read") || can(store, "storefront_analytics:read");
      return n.id === "admin"
        ? account.platform_admin
        : n.id === "dashboard"
          ? can(store, "dashboard:read", true) ||
            Boolean(
              store?.permissions.some((permission) =>
                permission.startsWith("bi_"),
              ),
            )
          : n.id === "queue"
            ? Boolean(store?.modules.includes("queue"))
            : n.id === "connections"
              ? can(store, "connections:write") || (can(store, "crm:read") && can(store, "crm:manage"))
              : n.id === "integration-health"
                ? can(store, "connections:write")
              : n.id === "team"
                ? can(store, "members:write")
                : n.id === "settings"
                  ? can(store, "store:read") || can(store, "targets:write")
                  : n.id === "shifts"
                    ? can(store, "shifts:read", true) ||
                      can(store, "attendance:read", true) ||
                      Boolean(store?.modules.includes("shifts"))
                    : can(store, n.id + ":read", true);
    })
    .map((n) => n.id);
}
export function AppShell({
  account,
  store,
  onStore,
  view,
  onView,
  children,
}: {
  account: Account;
  store?: Store;
  onStore: (id: string) => void;
  view: View;
  onView: (view: View) => void;
  children: ReactNode;
}) {
  const permitted = availableViews(account, store);
  const inPurchaseFeature = isPurchaseView(view) && view !== "purchases";
  const title =
    navigation.find((item) => item.id === view)?.label ??
    purchaseDestinations.find((item) => item.id === view)?.label ??
    "Dashboard";
  return (
    <WorkspaceFrame
      title={title}
      breadcrumbs={[
        { label: store?.name ?? "Lojas", onClick: () => onView("dashboard") },
        ...(inPurchaseFeature && permitted.includes("purchases")
          ? [{ label: "Compras", onClick: () => onView("purchases") }]
          : []),
      ]}
      active={inPurchaseFeature ? "purchases" : view}
      navigation={navigation
        .filter((item) => permitted.includes(item.id))
        .map((item) => ({
          id: item.id,
          label: item.label,
          icon: <item.icon size={16} />,
        }))}
      onNavigate={(id) => {
        if (permitted.includes(id as View)) onView(id as View);
      }}
      context={
        store ? (
          <FilterSelect
            label="Loja"
            value={store.id}
            onValueChange={onStore}
            options={account.stores.map((item) => ({
              value: item.id,
              label: item.name,
            }))}
          />
        ) : null
      }
      account={
        <UserMenu
          user={{ name: account.name, email: "" }}
          showTheme={false}
          onSignOut={async () => {
            if (process.env.NEXT_PUBLIC_DEMO_TOKEN) {
              window.location.reload();
              return;
            }
            await auth().signoutRedirect();
          }}
        />
      }
      actions={
        process.env.NEXT_PUBLIC_DEMO_TOKEN ? (
          <Badge tone="neutral" size="sm">
            Demonstração
          </Badge>
        ) : undefined
      }
    >
      {children}
    </WorkspaceFrame>
  );
}
