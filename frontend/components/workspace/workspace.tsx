"use client";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ShoppingCart } from "lucide-react";
import { Button } from "@/components/arc/button/button";
import { Alert } from "@/components/arc/alert/alert";
import { Skeleton } from "@/components/arc/skeleton/skeleton";
import { useResource } from "@/hooks/use-resource";
import { auth } from "@/lib/api";
import { takeKioskReturn } from "@/lib/kiosk-session";
import { isPurchaseView, purchaseHref } from "@/lib/purchase-location";
import {
  AppShell,
  type View,
  availableViews,
} from "@/components/workspace/app-shell";
import dynamic from "next/dynamic";
const Dashboard = dynamic(() =>
  import("@/components/workspace/dashboard").then((module) => module.Dashboard),
);
const Crm = dynamic(() => import("@/components/workspace/crm/crm").then((module) => module.Crm));
const Receiving = dynamic(() =>
  import("@/components/workspace/receiving").then((module) => module.Receiving),
);
import { Queue } from "@/components/workspace/queue";
import { Shifts } from "@/components/workspace/shifts";
import { Catalog } from "@/components/workspace/catalog";
import { Connections } from "@/components/workspace/connections";
import { IntegrationHealth } from "@/components/workspace/integration-health";
import { Team } from "@/components/workspace/team";
import { Settings } from "@/components/workspace/settings";
import { Admin } from "@/components/workspace/admin";
import { NothingHere } from "@/components/workspace/ui";
import { purchaseAccess, Purchases } from "@/components/workspace/purchases";
import { type Account } from "@/components/workspace/types";
import s from "@/components/workspace/workspace.module.css";

const Seasonal = dynamic(() =>
  import("@/components/workspace/seasonal").then((module) => module.Seasonal),
);

const storePreferenceKey = (subject: string) => `fq:workspace-store:${subject}`;

export function Workspace({
  initialView = "dashboard",
}: {
  initialView?: View;
}) {
  const router = useRouter();
  const account = useResource<Account>("/me");
  const [storeId, setStoreId] = useState(""),
    [view, setView] = useState<View>(initialView),
    [loginError, setLoginError] = useState("");
  const [storePreference, setStorePreference] = useState<{
    subject: string;
    id: string | null;
  }>();
  const subject = account.data?.subject;
  useEffect(() => {
    if (!subject) return;
    let id = null;
    try {
      id = window.localStorage.getItem(storePreferenceKey(subject));
    } catch {
      // The explicit store in the URL works when browser storage is unavailable.
    }
    setStorePreference({ subject, id });
  }, [subject]);
  useEffect(() => {
    function restoreLocation() {
      const kioskStore =
        window.location.pathname === "/" ? takeKioskReturn() : null;
      if (kioskStore) {
        window.location.replace(`/registro/${encodeURIComponent(kioskStore)}`);
        return;
      }

      const params = new URLSearchParams(window.location.search);
      setStoreId(params.get("store_id") || "");
      const requested = params.get("view");
      setView(
        window.location.pathname === "/crm"
          ? "crm"
          : window.location.pathname === "/integracoes/saude"
          ? "integration-health"
          : window.location.pathname === "/integracoes"
            ? "connections"
            : isPurchaseView(requested)
              ? requested
              : requested &&
                  [
                    "dashboard",
                    "queue",
                    "shifts",
                    "catalog",
                    "team",
                    "settings",
                    "admin",
                  ].includes(requested)
                ? (requested as View)
                : "dashboard",
      );
    }
    restoreLocation();
    window.addEventListener("popstate", restoreLocation);
    return () => window.removeEventListener("popstate", restoreLocation);
  }, [initialView]);
  function navigate(next: View, selectedStore = storeId) {
    setStoreId(selectedStore);
    setView(next);
    if (isPurchaseView(next)) {
      router.push(purchaseHref(next, selectedStore));
      return;
    }
    const path =
      next === "crm"
        ? "/crm"
        : next === "connections"
        ? "/integracoes"
        : next === "integration-health"
          ? "/integracoes/saude"
          : next === "dashboard"
            ? "/gestao"
            : "/";
    const params = new URLSearchParams();
    if (next === "dashboard" && selectedStore === storeId) {
      const previous = new URLSearchParams(window.location.search);
      for (const key of ["start", "end"])
        if (previous.get(key)) params.set(key, previous.get(key)!);
    }
    if (selectedStore) params.set("store_id", selectedStore);
    if (path === "/") params.set("view", next);
    router.push(path + (params.size ? "?" + params.toString() : ""));
  }
  if (!account.data || storePreference?.subject !== subject)
    return (
      <main className={s.login}>
        <a className={s.brand} href="/">
          Franquiliza
        </a>
        {account.loading || account.data ? (
          <Skeleton lines={4} label="Carregando sua conta" />
        ) : (
          <>
            <h1>Entrar na Franquiliza</h1>
            <p>Acesse as vendas, a equipe e a operação das suas lojas.</p>
            {loginError && (
              <Alert tone="danger" title="Não foi possível entrar">
                {loginError}
              </Alert>
            )}
            <Button
              onClick={async () => {
                try {
                  const url = new URL(window.location.href);
                  const purchaseView = url.searchParams.get("view");
                  if (url.pathname === "/" && isPurchaseView(purchaseView)) {
                    await auth().signinRedirect({
                      state: {
                        purchaseView,
                        storeId: url.searchParams.get("store_id"),
                      },
                    });
                    return;
                  }
                  const crmStore = url.pathname === "/crm" ? url.searchParams.get("store_id") : null;
                  await auth().signinRedirect(url.pathname === "/crm"
                    ? { state: { returnToCrm: true, storeId: crmStore } }
                    : undefined);
                } catch {
                  setLoginError("Verifique a conexão e tente novamente.");
                }
              }}
            >
              Entrar com sua conta
            </Button>
          </>
        )}
      </main>
    );
  const me = account.data;
  const requestedStore = me.stores.find((x) => x.id === storeId);
  const store =
    requestedStore ||
    me.stores.find((x) => x.id === storePreference?.id) ||
    me.stores[0];
  const allowed = availableViews(me, store);
  const currentView =
    isPurchaseView(view) || allowed.includes(view) ? view : allowed[0];
  let purchaseUnavailable: string | undefined;
  if (isPurchaseView(view)) {
    if (!store || (storeId && !requestedStore)) {
      purchaseUnavailable = "Loja indisponível para sua conta";
    } else {
      const access = purchaseAccess(store, view);
      if (access === "catalog-disabled") {
        purchaseUnavailable = "O Catálogo está desativado nesta loja.";
      } else if (access === "forbidden") {
        purchaseUnavailable = "Seu acesso nesta loja não inclui esta área de compras.";
      }
    }
  }
  return (
    <AppShell
      account={me}
      store={store}
      onStore={(id) => {
        if (store && !storeId) {
          const location = new URL(window.location.href);
          location.searchParams.set("store_id", store.id);
          window.history.replaceState(null, "", location);
        }
        setStorePreference({ subject: me.subject, id });
        try {
          window.localStorage.setItem(storePreferenceKey(me.subject), id);
        } catch {
          // Navigation still records the selection in the URL.
        }
        navigate(currentView || "dashboard", id);
      }}
      view={currentView || "dashboard"}
      onView={(next) => navigate(next, store?.id)}
    >
      {purchaseUnavailable ? (
        <NothingHere
          icon={<ShoppingCart />}
          title="Compras indisponíveis"
          description={purchaseUnavailable}
        />
      ) : currentView === "admin" ? (
        <Admin />
      ) : !store || !currentView ? (
        <NothingHere
          title={
            store ? "Nenhuma área disponível nesta loja" : "Nenhuma loja vinculada"
          }
          description={
            store ? undefined : "Peça ao administrador para vincular sua conta a uma loja."
          }
        />
      ) : (
        <div key={store.id} className={s.stack}>
          {currentView === "dashboard" && (
            <Dashboard store={store} subject={me.subject} />
          )}{" "}
          {currentView === "crm" && <Crm store={store} subject={me.subject} />}
          {currentView === "queue" && <Queue store={store} subject={me.subject} />}{" "}
          {currentView === "purchases" && (
            <Purchases store={store} onNavigate={setView} />
          )}
          {currentView === "seasonal" && <Seasonal store={store} />}{" "}
          {currentView === "shifts" && <Shifts store={store} account={me} />}{" "}
          {currentView === "catalog" && <Catalog store={store} />}{" "}
          {currentView === "receiving" && <Receiving store={store} />}
          {currentView === "connections" && (
            <Connections
              store={store}
              onHealth={() => navigate("integration-health", store.id)}
            />
          )}
          {currentView === "integration-health" && (
            <IntegrationHealth
              storeId={store.id}
              onManage={() => navigate("connections", store.id)}
            />
          )}
          {currentView === "team" && (
            <Team
              store={store}
              subject={me.subject}
              onAccountChange={account.reload}
            />
          )}
          {currentView === "settings" && <Settings store={store} />}
        </div>
      )}
    </AppShell>
  );
}
