"use client";

import { useState, type FormEvent } from "react";
import { Alert } from "@/components/arc/alert/alert";
import { Badge } from "@/components/arc/badge/badge";
import { Button } from "@/components/arc/button/button";
import { Card } from "@/components/arc/card/card";
import { Dialog, DialogClose, DialogContent, DialogTrigger } from "@/components/arc/dialog/dialog";
import { Input } from "@/components/arc/input/input";
import { useMutation, useResource } from "@/hooks/use-resource";
import { biValue } from "./bi-format";
import { ConfirmDialog, LoadState, SaveState } from "./ui";
import { IntegrationLogo } from "./integration-catalog";
import type { IntegrationProvider } from "./types";
import s from "./workspace.module.css";

const statuses = {
  pending: "Aguardando primeira consulta",
  synced: "Conectado",
  paused: "Desconectado",
  certificate_expired: "Certificado vencido",
  access_error: "Revise as credenciais",
  consent_required: "Revise o acesso no Inter",
  error: "Falha na consulta",
};

type BankLink = {
  id: string;
  account_suffix: string | null;
  certificate_expires_at: string;
  last_sync_at: string | null;
  status: keyof typeof statuses;
};

function accountLabel(link: BankLink) {
  return link.account_suffix ? `Conta ••${link.account_suffix}` : "Conta do Inter";
}

function InterSetup({ base, refresh, link }: {
  base: string;
  refresh: () => Promise<void>;
  link?: BankLink;
}) {
  const [open, setOpen] = useState(false);
  const [reading, setReading] = useState(false);
  const [fileError, setFileError] = useState("");
  const save = useMutation(refresh);
  const busy = reading || save.pending;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    const certificate = form.get("certificate"), privateKey = form.get("private_key");
    if (!(certificate instanceof File) || !(privateKey instanceof File)
      || certificate.size === 0 || privateKey.size === 0
      || certificate.size > 16384 || privateKey.size > 16384) {
      setFileError("Escolha o certificado e a chave privada emitidos pelo Inter, com até 16 KB cada.");
      return;
    }
    setReading(true);
    setFileError("");
    try {
      const [certificateText, keyText] = await Promise.all([certificate.text(), privateKey.text()]);
      if (await save.execute(base + "/inter", {
        feed_id: link?.id,
        account_number: form.get("account_number"),
        client_id: form.get("client_id"),
        client_secret: form.get("client_secret"),
        certificate: certificateText,
        private_key: keyText,
      })) setOpen(false);
    } catch {
      setFileError("Não foi possível ler os arquivos selecionados.");
    } finally {
      setReading(false);
    }
  }

  const title = link ? "Renovar certificado" : "Conectar Banco Inter";
  return (
    <Dialog open={open} onOpenChange={(next) => {
      if (busy) return;
      if (next) { save.clear(); setFileError(""); }
      setOpen(next);
    }}>
      <DialogTrigger asChild>
        <Button variant={link ? "secondary" : "primary"}>{title}</Button>
      </DialogTrigger>
      <DialogContent title={title} data-fq-system
        description="No Internet Banking Inter Empresas, crie uma integração com consulta de saldo e extrato e baixe o certificado e a chave.">
        <form className={s.form} onSubmit={submit} autoComplete="off">
          <a className={s.externalLink} href="https://ajuda.inter.co/conta-digital-pessoa-juridica/como-cadastrar-uma-api/" target="_blank" rel="noreferrer">
            Como emitir as credenciais no Inter ↗
          </a>
          <Input label="Conta corrente com dígito" name="account_number" inputMode="numeric" maxLength={28} required />
          <div className={s.formFields}>
            <Input label="Client ID" name="client_id" maxLength={512} required />
            <Input label="Client Secret" name="client_secret" type="password" autoComplete="new-password" maxLength={512} required />
          </div>
          <Input label="Certificado (.crt)" name="certificate" type="file" accept=".crt,.pem" required />
          <Input label="Chave privada (.key)" name="private_key" type="file" accept=".key,.pem" required />
          {fileError && <Alert title="Confira os arquivos" tone="danger">{fileError}</Alert>}
          <SaveState {...save} />
          <div className={s.actionsEnd}>
            <DialogClose asChild><Button type="button" variant="secondary" disabled={busy}>Cancelar</Button></DialogClose>
            <Button type="submit" loading={busy}>Salvar integração</Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function InterIntegrationCard({ provider, storeId, timezone }: {
  provider: IntegrationProvider;
  storeId: string;
  timezone: string;
}) {
  const base = `/stores/${storeId}/bank-integrations`;
  const accounts = useResource<{ items: BankLink[] }>(base, 30000);
  const pause = useMutation(accounts.reload);
  const [disconnecting, setDisconnecting] = useState<BankLink | null>(null);
  return (
    <Card
      title={provider.name}
      titlePrefix={<IntegrationLogo src={provider.logo_path} />}
      description={provider.description}
      action={<InterSetup base={base} refresh={accounts.reload} />}
    >
      <LoadState error={accounts.error} loading={!accounts.data && accounts.loading} retry={accounts.reload}>
        {accounts.data?.items.length === 0 && <p className={s.muted}>Nenhuma conta vinculada.</p>}
        {accounts.data?.items.map((link) => (
          <div className={s.integrationBinding} key={link.id}>
            <div>
              <strong>{accountLabel(link)}</strong>{" "}
              <Badge tone={link.status === "synced" ? "success" : link.status === "paused" ? "neutral" : "warning"}>
                {statuses[link.status]}
              </Badge>
              {link.status !== "paused" && (
                <p className={s.muted}>Certificado válido até {biValue(link.certificate_expires_at, "datetime", "BRL", timezone)}</p>
              )}
              {link.last_sync_at && (
                <p className={s.muted}>Última consulta em {biValue(link.last_sync_at, "datetime", "BRL", timezone)}</p>
              )}
            </div>
            <div className={s.actions}>
              {provider.configured && <InterSetup base={base} refresh={accounts.reload} link={link} />}
              {link.status !== "paused" && (
                <Button variant="ghost" onClick={() => { pause.clear(); setDisconnecting(link); }}>Desconectar</Button>
              )}
            </div>
          </div>
        ))}
      </LoadState>
      {disconnecting && (
        <ConfirmDialog open onOpenChange={(open) => { if (!open) setDisconnecting(null); }}
          title={`Desconectar ${accountLabel(disconnecting).toLowerCase()}?`}
          description="A coleta vai parar e as credenciais serão removidas. Os saldos já consultados ficam no histórico."
          confirmLabel="Desconectar conta" pending={pause.pending} error={pause.error}
          onConfirm={() => pause.execute(`${base}/inter/${disconnecting.id}/pause`)} />
      )}
    </Card>
  );
}
