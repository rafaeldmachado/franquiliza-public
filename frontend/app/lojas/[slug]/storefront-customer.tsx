"use client";

import { useEffect, useState, type CSSProperties, type FormEvent } from "react";
import { Button } from "@/components/arc/button/button";
import { Checkbox } from "@/components/arc/checkbox/checkbox";
import { Dialog, DialogContent } from "@/components/arc/dialog/dialog";
import { Input } from "@/components/arc/input/input";
import s from "./storefront.module.css";

type Customer = { phone: string; token: string; name?: string | null };
const reminderDelay = 30 * 24 * 60 * 60 * 1000;

function saveReminder(key: string) {
  try { localStorage.setItem(key, String(Date.now() + reminderDelay)); } catch {}
}

export function useStorefrontCustomer(slug: string, deferPrompt: boolean) {
  const key = `franquiliza:customer:v1:${slug}`;
  const reminderKey = key + ":remind-at";
  const endpoint = `/api/v1/public/stores/${encodeURIComponent(slug)}/customer`;
  const [customer, setCustomer] = useState<Customer>();
  const [likes, setLikes] = useState<string[]>([]);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [dismissed, setDismissed] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    async function restore() {
      try {
        const legacyDismissal = sessionStorage.getItem(key) === "dismissed";
        if (legacyDismissal) {
          if (Number(localStorage.getItem(reminderKey)) <= Date.now()) {
            saveReminder(reminderKey);
          }
          sessionStorage.removeItem(key);
        }
        setDismissed(Number(localStorage.getItem(reminderKey)) > Date.now());
        const saved = JSON.parse(localStorage.getItem(key) || "null") as Customer | null;
        if (saved && /^\+55\d{11}$/.test(saved.phone) && /^[\w-]{43}$/.test(saved.token)) {
          setCustomer(saved);
          const response = await fetch(endpoint, {
            cache: "no-store",
            headers: { "X-Storefront-Customer": saved.token },
            signal: controller.signal,
          });
          if (controller.signal.aborted) return;
          if (response.ok) {
            const result = await response.json() as { name?: string | null; likes: string[] };
            if (controller.signal.aborted) return;
            setCustomer({ ...saved, name: result.name ?? saved.name });
            setLikes(result.likes);
          }
          if (response.status === 401) {
            setCustomer(undefined);
            localStorage.removeItem(key);
          }
        }
      } catch {
        // A blocked storage or network request does not prevent browsing.
      } finally {
        if (!controller.signal.aborted) setLoaded(true);
      }
    }
    void restore();
    return () => controller.abort();
  }, [endpoint, key, reminderKey]);

  const suggestEnrollment = loaded && !customer && !dismissed && !deferPrompt;
  useEffect(() => {
    if (suggestEnrollment) saveReminder(reminderKey);
  }, [reminderKey, suggestEnrollment]);

  function deferEnrollment() {
    setDismissed(true);
    saveReminder(reminderKey);
  }

  function dismiss() {
    setOpen(false);
    setError("");
    if (!customer) deferEnrollment();
  }

  async function mutate(operation: object) {
    setBusy(true);
    setError("");
    try {
      const response = await fetch(endpoint, {
        method: "POST",
        cache: "no-store",
        headers: {
          "Content-Type": "application/json",
          ...(customer && { "X-Storefront-Customer": customer.token }),
        },
        body: JSON.stringify(operation),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Tente novamente.");
      return result;
    } finally {
      setBusy(false);
    }
  }

  async function register(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    try {
      const { phone, token, name } = await mutate({
        operation: "register",
        name: data.get("name"),
        phone: data.get("phone"),
        marketing: data.has("marketing"),
      }) as Customer;
      const saved = { phone, token, name };
      setCustomer(saved);
      setOpen(false);
      try { localStorage.setItem(key, JSON.stringify(saved)); } catch {}
    } catch (error) {
      setError(error instanceof Error ? error.message : "Tente novamente.");
    }
  }

  async function forget() {
    try {
      await mutate({ operation: "forget" });
      setCustomer(undefined);
      setLikes([]);
      dismiss();
      deferEnrollment();
      try { localStorage.removeItem(key); } catch {}
    } catch (error) {
      setError(error instanceof Error ? error.message : "Tente novamente.");
    }
  }

  async function like(sku: string, group: string) {
    if (!customer) {
      setOpen(true);
      return false;
    }
    if (busy) return false;
    const liked = !likes.includes(group);
    const result = await mutate({ operation: "like", sku, liked });
    setLikes((current) => result.liked
      ? [...new Set([...current, result.product])]
      : current.filter((id) => id !== result.product));
    return true;
  }

  return {
    customer, likes, like, busy, error, register, forget, dismiss,
    prompt: () => { setError(""); setOpen(true); },
    open: open || suggestEnrollment,
  };
}

export function StorefrontCustomerDialog({
  identity, style,
}: {
  identity: ReturnType<typeof useStorefrontCustomer>;
  style: CSSProperties;
}) {
  return (
    <Dialog open={identity.open} onOpenChange={(open) => { if (!open && !identity.busy) identity.dismiss(); }}>
      <DialogContent
        className={s.customerDialog}
        title={identity.customer ? "Seu cadastro" : "Curta suas peças favoritas"}
        description={identity.customer
          ? "Ao remover o cadastro, você deixa de receber ofertas e suas curtidas deste navegador ficam inativas."
          : "Informe seu celular para curtir peças. A loja usa o número e as curtidas para entender suas preferências."}
        style={style}
        onCloseAutoFocus={(event) => event.preventDefault()}
      >
        {identity.customer ? (
          <div className={s.customerForm}>
            <p>{[identity.customer.name, identity.customer.phone].filter(Boolean).join(" · ")}</p>
            {identity.error && <small role="alert">{identity.error}</small>}
            <Button variant="secondary" loading={identity.busy} onClick={identity.forget}>Remover meu cadastro</Button>
          </div>
        ) : (
          <form className={s.customerForm} onSubmit={identity.register}>
            <Input label="Nome (opcional)" name="name" autoComplete="name" maxLength={100} />
            <Input label="Celular com DDD" name="phone" type="tel" autoComplete="tel" maxLength={30} required />
            <Checkbox name="marketing" label="Quero receber novidades e ofertas desta loja pelo WhatsApp." />
            {identity.error && <small role="alert">{identity.error}</small>}
            <div className={s.customerActions}>
              <Button type="button" variant="secondary" onClick={identity.dismiss}>Agora não</Button>
              <Button type="submit" loading={identity.busy}>Cadastrar</Button>
            </div>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}
