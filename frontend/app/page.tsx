"use client";

import { useEffect, useRef, useState } from "react";
import { Alert } from "@/components/arc/alert/alert";
import { finishFloorSignout } from "@/lib/floor-auth";
import { Workspace } from "@/components/workspace/workspace";
import s from "@/components/workspace/workspace.module.css";

export default function Home() {
  const checked = useRef(false);
  const [status, setStatus] = useState<"checking" | "ready" | "error">(
    "checking",
  );
  useEffect(() => {
    if (checked.current) return;
    checked.current = true;
    finishFloorSignout()
      .then((isFloor) => {
        if (!isFloor) setStatus("ready");
      })
      .catch(() => setStatus("error"));
  }, []);
  if (status === "checking") return null;
  if (status === "error")
    return (
      <main className={s.login}>
        <Alert tone="danger" title="Não foi possível preparar a sessão da loja">
          Abra novamente o link da Lista da vez.
        </Alert>
      </main>
    );
  return <Workspace />;
}
