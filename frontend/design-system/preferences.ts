"use client";

import { useCallback, useEffect, useState } from "react";

/** Scope with user/tenant/store/topic IDs in the application. Store preferences, never business records. */
export function useSavedPreference<T extends string>(scope: string, fallback: T, allowed: readonly T[]) {
  const [value, setValue] = useState<T>(fallback);
  const [loadedScope, setLoadedScope] = useState<string | null>(null);
  useEffect(() => {
    let next = fallback;
    try {
      const stored = localStorage.getItem(`fq:ui:v1:${scope}`);
      if (stored && allowed.includes(stored as T)) next = stored as T;
    } catch { /* Storage denied: retain a functioning in-memory preference. */ }
    setValue(next);
    setLoadedScope(scope);
  }, [scope, fallback, allowed]);
  const update = useCallback((next: T) => {
    if (!allowed.includes(next)) return;
    setValue(next);
    if (loadedScope === scope) {
      try { localStorage.setItem(`fq:ui:v1:${scope}`, next); } catch { /* Quota/private mode. */ }
    }
  }, [scope, allowed, loadedScope]);
  return [loadedScope === scope ? value : fallback, update] as const;
}
