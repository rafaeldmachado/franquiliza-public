"use client";

import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/arc/button/button";
import { browserOptOut, StorefrontActivity } from "./storefront-activity";
import s from "./storefront.module.css";

type Preference = "allow" | "deny" | "unset" | "private";

function preference(value: string | null): Preference {
  if (browserOptOut()) return "private";
  return value === "allow" || value === "deny" ? value : "unset";
}

export function useStorefrontPrivacy(enabled: boolean, slug: string, selection: Parameters<StorefrontActivity["applied"]>[0]) {
  const [choice, setChoice] = useState<Preference>();
  const [activity, setActivity] = useState<StorefrontActivity>();
  const key = `franquiliza:storefront-privacy:v1:${slug}`;
  const snapshot = useRef(selection);

  useEffect(() => { snapshot.current = selection; });
  useEffect(() => {
    if (!enabled) return;
    try {
      setChoice(preference(localStorage.getItem(key)));
    } catch {
      setChoice(preference(null));
    }
    const sync = (event: StorageEvent) => {
      if (event.key === key || event.key === null) setChoice(preference(event.newValue));
    };
    window.addEventListener("storage", sync);
    return () => window.removeEventListener("storage", sync);
  }, [enabled, key]);

  useEffect(() => {
    if (!enabled || choice !== "allow") {
      setActivity(undefined);
      return;
    }
    let visit: StorefrontActivity | undefined;
    const scheduled = window.setTimeout(() => {
      try {
        visit = new StorefrontActivity(slug, snapshot.current);
        setActivity(visit);
      } catch {
        // The catalog remains usable in browsers without the tracking APIs.
      }
    }, 0);
    return () => {
      window.clearTimeout(scheduled);
      visit?.stop();
    };
  }, [choice, enabled, slug]);

  useEffect(() => {
    if (choice && choice !== "allow") activity?.stop(true);
  }, [activity, choice]);

  const choose = (next: "allow" | "deny") => {
    if (next === "deny") activity?.stop(true);
    try {
      localStorage.setItem(key, next);
    } catch {
      // The explicit choice still applies to this document.
    }
    setChoice(preference(next));
  };
  return { choice, choose, activity: choice === "allow" ? activity : undefined };
}

export function StorefrontPrivacy({ choice, choose }: Pick<ReturnType<typeof useStorefrontPrivacy>, "choice" | "choose">) {
  const [editing, setEditing] = useState(false);
  if (!choice || choice === "private") return null;
  if (choice !== "unset" && !editing) {
    return (
      <Button size="sm" variant="ghost" onClick={() => setEditing(true)}>
        Preferências de privacidade
      </Button>
    );
  }
  return (
    <section className={s.privacy} aria-label="Preferências de privacidade">
      <div>
        <strong>Análise da vitrine</strong>
        <p>Se você permitir, a loja mede a navegação, o uso da sacola e os cliques de consulta. Uma localização aproximada pode ser estimada pelo IP.</p>
      </div>
      <div className={s.privacyActions}>
        <Button size="sm" variant="secondary" onClick={() => { choose("deny"); setEditing(false); }}>Recusar</Button>
        <Button size="sm" onClick={() => { choose("allow"); setEditing(false); }}>Permitir análise</Button>
      </div>
    </section>
  );
}
