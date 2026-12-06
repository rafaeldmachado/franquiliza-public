"use client";
import { useEffect, useRef, useState } from "react";
import { auth } from "@/lib/api";
import { finishFloorSignin } from "@/lib/floor-auth";
import { kioskSessionKey, kioskTarget } from "@/lib/kiosk-session";
import { varejonlineCallbackTarget } from "@/lib/erp-oauth";
import { purchaseSignInTarget } from "@/lib/purchase-location";
import { Alert } from "@/components/arc/alert/alert";
import { Skeleton } from "@/components/arc/skeleton/skeleton";
import s from "@/components/workspace/workspace.module.css";
export default function Callback() {
  const [error, setError] = useState("");
  const handled = useRef(false);
  useEffect(() => {
    if (handled.current) return;
    handled.current = true;
    const erpTarget = varejonlineCallbackTarget(window.location.search);
    if (erpTarget) {
      window.location.replace(erpTarget);
      return;
    }
    finishFloorSignin()
      .then(async (isFloor) => {
        if (isFloor) return;
        const user = await auth().signinRedirectCallback();
        const store = kioskTarget(user.state);
        if (store) {
          sessionStorage.setItem(kioskSessionKey, store);
          window.location.replace(`/registro/${encodeURIComponent(store)}`);
        } else {
          const purchaseTarget = purchaseSignInTarget(user.state);
          if (purchaseTarget) {
            window.location.replace(purchaseTarget);
            return;
          }
          const destination = user.state as { returnToCrm?: boolean; storeId?: unknown } | undefined;
          if (destination?.returnToCrm === true) {
            const query = typeof destination.storeId === "string"
              ? `?store_id=${encodeURIComponent(destination.storeId)}` : "";
            window.location.replace(`/crm${query}`);
          } else window.location.replace("/");
        }
      })
      .catch(() =>
        setError("Volte à página inicial e tente entrar novamente."),
      );
  }, []);
  return (
    <main className={s.login}>
      {error ? (
        <Alert tone="danger" title="Não foi possível entrar">
          {error}
        </Alert>
      ) : (
        <Skeleton lines={3} label="Validando sua sessão" />
      )}
    </main>
  );
}
