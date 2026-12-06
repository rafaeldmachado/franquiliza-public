"use client";

import { useState } from "react";
import { Alert } from "@/components/arc/alert/alert";
import { Button } from "@/components/arc/button/button";
import { Badge } from "@/components/arc/badge/badge";
import { Card } from "@/components/arc/card/card";
import { Input } from "@/components/arc/input/input";
import { Switch } from "@/components/arc/switch/switch";
import { UnavailableIntegration } from "./integration-catalog";
import { useMutation, useResource } from "@/hooks/use-resource";
import s from "./workspace.module.css";

export function BigDataCorpSettings({ tenant }: { tenant: string }) {
  const path = `/tenants/${tenant}/integrations/bigdatacorp`;
  const config = useResource<{
    enabled: boolean;
    credentials_saved: boolean;
    available: boolean;
  }>(path);
  const mutation = useMutation(config.reload);
  const [token, setToken] = useState("");
  const [tokenId, setTokenId] = useState("");
  const [enable, setEnable] = useState<boolean>();
  const [month, setMonth] = useState("");
  const usage = useResource<{
    requests: number;
    billable: number;
    non_billable: number;
    billability_unknown: number;
  }>(
    config.data?.available && month
      ? `/tenants/${tenant}/usage/bigdatacorp?period=${month}`
      : null,
  );
  if (!config.data) return null;
  if (!config.data.available)
    return <UnavailableIntegration title="BigDataCorp" />;
  const enabled = enable ?? config.data.enabled;
  async function save() {
    if (
      await mutation.execute(
        path,
        {
          enabled,
          ...(token && tokenId
            ? { access_token: token, token_id: tokenId }
            : {}),
        },
        "PUT",
      )
    ) {
      setToken("");
      setTokenId("");
      setEnable(undefined);
    }
  }
  return (
    <Card
      title="BigDataCorp"
      meta={
        <Badge tone={config.data.enabled ? "success" : "neutral"}>
          {config.data.credentials_saved
            ? config.data.enabled
              ? "Ativa"
              : "Desativada"
            : "Não conectada"}
        </Badge>
      }
    >
      <div className={s.stack}>
        <Switch
          checked={enabled}
          onCheckedChange={setEnable}
          label="Ativar dados cadastrais na rede"
        />
        <Input
          label="AccessToken"
          type="password"
          autoComplete="off"
          value={token}
          onChange={(event) => setToken(event.target.value)}
        />
        <Input
          label="TokenId"
          type="password"
          autoComplete="off"
          value={tokenId}
          onChange={(event) => setTokenId(event.target.value)}
        />
        {mutation.error && <Alert tone="danger" title={mutation.error} />}
        {mutation.saved && <span role="status">Configuração salva.</span>}
        <div className={s.actions}>
          <Button
            disabled={
              !!token !== !!tokenId ||
              (!token && enabled === config.data.enabled)
            }
            loading={mutation.pending}
            onClick={() => void save()}
          >
            Salvar integração
          </Button>
          <Button
            variant="secondary"
            aria-expanded={!!month}
            onClick={() =>
              setMonth(month ? "" : new Date().toISOString().slice(0, 7))
            }
          >
            Consultar uso
          </Button>
        </div>
        {month && (
          <Input
            label="Mês de uso (UTC)"
            type="month"
            value={month}
            onChange={(event) => setMonth(event.target.value)}
          />
        )}
        {usage.error && <Alert tone="danger" title={usage.error} />}
        {usage.data && (
          <p role="status">
            {usage.data.requests} consultas · {usage.data.billable} cobradas ·{" "}
            {usage.data.non_billable} sem cobrança ·{" "}
            {usage.data.billability_unknown} com cobrança desconhecida
          </p>
        )}
      </div>
    </Card>
  );
}
