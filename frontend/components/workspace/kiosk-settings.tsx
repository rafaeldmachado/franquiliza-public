"use client";

import { useState, type ReactNode } from "react";
import { Alert } from "@/components/arc/alert/alert";
import { Button } from "@/components/arc/button/button";
import { Input } from "@/components/arc/input/input";
import { api, auth } from "@/lib/api";
import { kioskLogoutKey } from "@/lib/kiosk-session";
import { useResource } from "@/hooks/use-resource";
import { ConfirmDialog, LoadState, Section } from "./ui";
import type { Store } from "./types";
import s from "./workspace.module.css";

type PinStatus = { configured: boolean; generated_pin?: string | null };
type Collector = { id: string; name: string; expires_at: string };

export function KioskSettings({
  store,
  manage,
  terminalSwitch,
}: {
  store: Store;
  manage: boolean;
  terminalSwitch?: ReactNode;
}) {
  const base = "/stores/" + encodeURIComponent(store.id) + "/workforce/kiosk";
  return (
    <div className={s.stack}>
      <PersonalPin base={base} />
      {manage && (
        <CollectorSettings
          base={base}
          store={store}
          terminalSwitch={terminalSwitch}
        />
      )}
    </div>
  );
}

function PersonalPin({ base }: { base: string }) {
  const path = base + "/pin";
  const status = useResource<PinStatus>(path);
  const [busy, setBusy] = useState(false);
  const [generated, setGenerated] = useState("");
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState("");

  async function save(pin?: string) {
    setBusy(true);
    setError("");
    setSaved(false);
    setGenerated("");
    try {
      const result: PinStatus = await api(path, {
        method: "PUT",
        body: JSON.stringify({ pin }),
      });
      setGenerated(result.generated_pin ?? "");
      setSaved(true);
      await status.reload();
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
    } finally {
      setBusy(false);
    }
  }

  return (
    <Section title="Meu PIN do terminal">
      <LoadState
        loading={status.loading && !status.data}
        error={status.error}
        retry={status.reload}
      >
        {status.data && (
          <form
            className={s.form}
            onSubmit={async (event) => {
              event.preventDefault();
              const form = event.currentTarget;
              if (await save(String(new FormData(form).get("pin"))))
                form.reset();
            }}
          >
            <p>
              {status.data.configured
                ? "PIN pessoal cadastrado nesta loja."
                : "Gere um PIN pessoal para usar o terminal desta loja."}
            </p>
            {error && (
              <Alert tone="danger" title="PIN indisponível">
                {error}
              </Alert>
            )}
            {generated && (
              <Alert tone="success" title="Seu novo PIN">
                <strong>{generated}</strong>
                <Button
                  variant="ghost"
                  type="button"
                  onClick={() => setGenerated("")}
                >
                  Ocultar PIN
                </Button>
              </Alert>
            )}
            {saved && !generated && (
              <Alert tone="success" title="PIN atualizado" />
            )}
            {status.data.configured && (
              <Input
                label="Novo PIN"
                name="pin"
                type="password"
                autoComplete="new-password"
                inputMode="numeric"
                pattern="[0-9]{6}"
                maxLength={6}
                required
                disabled={busy}
              />
            )}
            <div className={s.actions}>
              {status.data.configured && (
                <Button type="submit" loading={busy}>
                  Alterar PIN
                </Button>
              )}
              <Button
                type="button"
                variant={status.data.configured ? "secondary" : "primary"}
                disabled={busy}
                onClick={() => void save()}
              >
                {status.data.configured ? "Gerar outro PIN" : "Gerar PIN"}
              </Button>
            </div>
          </form>
        )}
      </LoadState>
    </Section>
  );
}

function CollectorSettings({
  base,
  store,
  terminalSwitch,
}: {
  base: string;
  store: Store;
  terminalSwitch?: ReactNode;
}) {
  const path = base + "/collectors";
  const devices = useResource<Collector[]>(path);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<Collector>();

  return (
    <Section title="Terminais da loja" action={terminalSwitch}>
      {error && !selected && (
        <Alert tone="danger" title="Terminal indisponível">
          {error}
        </Alert>
      )}
      <form
        className={s.form}
        onSubmit={async (event) => {
          event.preventDefault();
          setBusy(true);
          setError("");
          try {
            const name = new FormData(event.currentTarget).get("name");
            await api(path, { method: "POST", body: JSON.stringify({ name }) });
            sessionStorage.setItem(kioskLogoutKey, store.id);
            try {
              await auth().signoutRedirect();
            } catch {
              sessionStorage.removeItem(kioskLogoutKey);
              throw new Error(
                "O dispositivo foi habilitado. Saia da sua conta antes de abrir o terminal.",
              );
            }
          } catch (e) {
            setError((e as Error).message);
            setBusy(false);
          }
        }}
      >
        <Input
          label="Nome do dispositivo"
          name="name"
          required
          maxLength={80}
        />
        <Button loading={busy} type="submit">
          Habilitar neste dispositivo
        </Button>
      </form>
      <LoadState
        loading={devices.loading && !devices.data}
        error={devices.error}
        retry={devices.reload}
      >
        {devices.data?.map((device) => (
          <div className={s.actions} key={device.id}>
            <span>{device.name}</span>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                setError("");
                setSelected(device);
              }}
            >
              Desabilitar
            </Button>
          </div>
        ))}
      </LoadState>
      <ConfirmDialog
        open={Boolean(selected)}
        onOpenChange={(open) => {
          if (!open) setSelected(undefined);
        }}
        title="Desabilitar terminal?"
        description={selected?.name ?? ""}
        confirmLabel="Desabilitar terminal"
        pending={busy}
        error={error}
        onConfirm={async () => {
          if (!selected) return false;
          setBusy(true);
          setError("");
          try {
            await api(path + "/" + encodeURIComponent(selected.id), {
              method: "DELETE",
            });
            await devices.reload();
            setSelected(undefined);
            return true;
          } catch (e) {
            setError((e as Error).message);
            return false;
          } finally {
            setBusy(false);
          }
        }}
      />
    </Section>
  );
}
