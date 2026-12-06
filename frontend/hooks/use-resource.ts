"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "@/lib/api";

export function useResource<T>(path: string | null, pollMs = 0, request = api) {
  const [data, setData] = useState<T>(),
    [error, setError] = useState(""),
    [loading, setLoading] = useState(Boolean(path));
  const [loadedPath, setLoadedPath] = useState(path);
  const version = useRef(0);
  const pending = useRef<number | null>(null);
  const reload = useCallback(async () => {
    if (!path) return;
    const requestVersion = ++version.current;
    pending.current = requestVersion;
    setLoading(true);
    try {
      const next = await request(path);
      if (requestVersion === version.current) {
        setData(next);
        setError("");
      }
    } catch (e) {
      if (requestVersion === version.current) {
        if (e instanceof ApiError && (e.status === 401 || e.status === 403))
          setData(undefined);
        setError((e as Error).message);
      }
    } finally {
      if (pending.current === requestVersion) pending.current = null;
      if (requestVersion === version.current) setLoading(false);
    }
  }, [path, request]);
  useEffect(() => {
    setLoadedPath(path);
    setData(undefined);
    setError("");
    setLoading(Boolean(path));
    void reload();
    const timer = pollMs ? setInterval(() => {
      if (pending.current !== version.current) void reload();
    }, pollMs) : undefined;
    return () => {
      version.current++;
      if (timer) clearInterval(timer);
    };
  }, [reload, pollMs, path]);
  return loadedPath === path
    ? { data, error, loading, reload }
    : { data: undefined, error: "", loading: Boolean(path), reload };
}
export function useMutation(refresh: () => Promise<void>, request = api) {
  const [pending, setPending] = useState(false),
    [error, setError] = useState(""),
    [saved, setSaved] = useState(false);
  const inFlight = useRef(false);
  const clear = useCallback(() => {
    setError("");
    setSaved(false);
  }, []);
  const execute = async (
    path: string,
    body?: unknown,
    method = "POST",
    operationKey?: string,
  ) => {
    if (inFlight.current) return false;
    inFlight.current = true;
    setPending(true);
    setError("");
    setSaved(false);
    try {
      await request(path, {
        method,
        headers: { "Idempotency-Key": operationKey || crypto.randomUUID() },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
      await refresh();
      setSaved(true);
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
    } finally {
      inFlight.current = false;
      setPending(false);
    }
  };
  return { pending, error, saved, execute, clear };
}
