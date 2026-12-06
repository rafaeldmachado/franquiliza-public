"use client";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/arc/button/button";
import { Select } from "@/components/arc/select/select";
import { Card } from "@/components/arc/card/card";
import { Badge } from "@/components/arc/badge/badge";
import { Alert } from "@/components/arc/alert/alert";
import { api } from "@/lib/api";
import { useResource, useMutation } from "@/hooks/use-resource";
import { PageHeading, Section, LoadState, SaveState } from "./ui";
import {
  can,
  type Store,
  type Connection,
  type IntegrationProvider,
} from "./types";
import { InterIntegrationCard } from "./bank-integrations";
import {
  IntegrationGroup,
  IntegrationLogo,
  UnavailableIntegration,
} from "./integration-catalog";
import { BigDataCorpSettings } from "./bigdatacorp-settings";
import { CommunicationsIntegrations } from "./crm/communications-integrations";
import s from "./workspace.module.css";

function BranchSelection({
  storeId,
  connection,
  onComplete,
  onAuthorize,
}: {
  storeId: string;
  connection: Connection;
  onComplete: () => Promise<void>;
  onAuthorize: () => void;
}) {
  const [offset, setOffset] = useState(0),
    [selected, setSelected] = useState("");
  const base = `/stores/${storeId}/connections/${connection.id}`;
  const branches = useResource<{
    items: { id: string; name: string }[];
    next_offset: number | null;
  }>(`${base}/branches?offset=${offset}`);
  const mutation = useMutation(onComplete);
  return (
    <Section
      title="Escolha a loja no Varejonline"
      description="Sua conta foi autorizada. Selecione a loja que corresponde a esta unidade da Franquiliza."
      action={
        <Button
          variant="ghost"
          loading={mutation.pending}
          onClick={() =>
            mutation.execute(base + "/onboarding", undefined, "DELETE")
          }
        >
          Cancelar vinculação
        </Button>
      }
    >
      <SaveState {...mutation} />
      {branches.error && (
        <Button variant="secondary" onClick={onAuthorize}>
          Autorizar novamente
        </Button>
      )}
      <LoadState
        error={branches.error}
        loading={!branches.data && branches.loading}
        retry={branches.reload}
      >
        {branches.data && (
          <form
            className={s.form}
            onSubmit={async (event) => {
              event.preventDefault();
              if (
                await mutation.execute(base + "/branch", {
                  branch_id: selected,
                })
              )
                setSelected("");
            }}
          >
            {branches.data.items.length ? (
              <Select
                label="Loja autorizada"
                placeholder="Selecione uma loja"
                value={selected}
                onValueChange={setSelected}
                options={branches.data.items.map((b) => ({
                  value: b.id,
                  label: b.name,
                }))}
              />
            ) : (
              <Alert tone="info" title="Nenhuma loja ativa nesta página">
                Confira o acesso autorizado no ERP ou consulte as outras
                páginas.
              </Alert>
            )}
            <div className={s.actions}>
              {offset > 0 && (
                <Button
                  variant="ghost"
                  type="button"
                  disabled={mutation.pending || branches.loading}
                  onClick={() => {
                    setOffset(offset - 100);
                    setSelected("");
                  }}
                >
                  Página anterior
                </Button>
              )}
              {branches.data.next_offset !== null && (
                <Button
                  variant="ghost"
                  type="button"
                  disabled={mutation.pending || branches.loading}
                  onClick={() => {
                    setOffset(branches.data!.next_offset!);
                    setSelected("");
                  }}
                >
                  Mais lojas
                </Button>
              )}
              <Button
                type="submit"
                disabled={!selected || branches.loading}
                loading={mutation.pending}
              >
                Vincular loja
              </Button>
            </div>
          </form>
        )}
      </LoadState>
    </Section>
  );
}

export function Connections({
  store,
  onHealth,
}: {
  store: Store;
  onHealth: () => void;
}) {
  const { id: storeId, tenant_id: tenantId, timezone } = store;
  const general = can(store, "connections:write");
  const base = `/stores/${storeId}`;
  const providers = useResource<{ items: IntegrationProvider[] }>(
    general ? base + "/integrations" : null,
  );
  const connections = useResource<Connection[]>(
    general ? base + "/connections" : null,
  );
  const erps =
    providers.data?.items.filter((provider) => provider.type === "erp") ?? [];
  const banks =
    providers.data?.items.filter((provider) => provider.type === "bank") ?? [];
  const [error, setError] = useState(""),
    [authorizing, setAuthorizing] = useState("");
  const [outcome, setOutcome] = useState<string | null>(null);
  useEffect(() => {
    setOutcome(new URLSearchParams(window.location.search).get("oauth"));
  }, []);
  const authorizingRequest = useRef(false);
  async function authorize(provider: string, connectionId?: string) {
    if (authorizingRequest.current) return;
    authorizingRequest.current = true;
    setError("");
    setAuthorizing(provider);
    try {
      const result = await api(
        connectionId
          ? `${base}/connections/${connectionId}/authorize`
          : `${base}/integrations/${provider}/authorize`,
        { method: "POST" },
      );
      window.location.assign(result.url);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      authorizingRequest.current = false;
      setAuthorizing("");
    }
  }
  return (
    <>
      <PageHeading
        title="Integrações"
        description="Conecte os sistemas usados pela sua loja."
        action={
          general && (
            <Button variant="secondary" onClick={onHealth}>
              Ver saúde das integrações
            </Button>
          )
        }
      />
      {(outcome === "canceled" || outcome === "failed") && (
        <Alert
          tone={outcome === "canceled" ? "info" : "danger"}
          title={
            outcome === "canceled"
              ? "Autorização cancelada"
              : "Não foi possível concluir a autorização"
          }
        >
          Você pode tentar conectar novamente abaixo.
        </Alert>
      )}
      {error && (
        <Alert tone="danger" title="Não foi possível conectar">
          {error}
        </Alert>
      )}
      <LoadState
        error={connections.error}
        loading={!connections.data && connections.loading}
        retry={connections.reload}
      >
        {(connections.data || [])
          .filter(
            (c) =>
              c.status === "branch_selection_required" &&
              erps.some((p) => p.id === c.provider && p.configured),
          )
          .map((connection) => (
            <BranchSelection
              key={connection.id}
              storeId={storeId}
              connection={connection}
              onComplete={connections.reload}
              onAuthorize={() => authorize("varejonline", connection.id)}
            />
          ))}
      </LoadState>
      <LoadState
        error={providers.error}
        loading={!providers.data && providers.loading}
        retry={providers.reload}
      >
        {erps.length > 0 && (
          <IntegrationGroup title="ERPs">
            {erps.map((provider) => {
              if (!provider.implemented || !provider.configured)
                return (
                  <UnavailableIntegration
                    key={provider.id}
                    title={provider.name}
                    icon={<IntegrationLogo src={provider.logo_path} />}
                  />
                );
              const bound = (connections.data || []).filter(
                (c) => c.provider === provider.id && c.branch_id,
              );
              const connected = bound.some((c) => c.status === "connected");
              const pending = (connections.data || []).some(
                (c) =>
                  c.provider === provider.id &&
                  c.status === "branch_selection_required",
              );
              return (
                <Card
                  key={provider.id}
                  title={provider.name}
                  titlePrefix={<IntegrationLogo src={provider.logo_path} />}
                  description={provider.description}
                  meta={
                    <Badge
                      tone={
                        connected
                          ? "success"
                          : bound.length
                            ? "warning"
                            : "neutral"
                      }
                    >
                      {connected
                        ? "Conectado"
                        : bound.length
                          ? "Renove o acesso"
                          : "Não conectado"}
                    </Badge>
                  }
                  action={
                    <Button
                      variant={bound.length ? "secondary" : "primary"}
                      disabled={
                        pending ||
                        connections.loading ||
                        Boolean(connections.error) ||
                        Boolean(authorizing)
                      }
                      loading={authorizing === provider.id}
                      onClick={() => authorize(provider.id)}
                    >
                      {pending
                        ? "Selecione a loja acima"
                        : bound.length
                          ? "Conectar outra conta"
                          : "Conectar"}
                    </Button>
                  }
                >
                  {bound.map((connection) => (
                    <div key={connection.id} className={s.integrationBinding}>
                      <span>{connection.branch_name || "Loja vinculada"}</span>
                      <Button
                        variant="ghost"
                        loading={authorizing === provider.id}
                        disabled={Boolean(authorizing)}
                        onClick={() => authorize(provider.id, connection.id)}
                      >
                        {connection.status === "reconnect_required" ||
                        connection.status === "disconnected"
                          ? "Reconectar"
                          : "Renovar acesso"}
                      </Button>
                    </div>
                  ))}
                </Card>
              );
            })}
          </IntegrationGroup>
        )}
        {banks.length > 0 && (
          <IntegrationGroup title="Bancos">
            {banks.map((provider) =>
              provider.id === "inter" && provider.configured ? (
                <InterIntegrationCard
                  key={provider.id}
                  provider={provider}
                  storeId={storeId}
                  timezone={timezone}
                />
              ) : (
                <UnavailableIntegration
                  key={provider.id}
                  title={provider.name}
                  icon={<IntegrationLogo src={provider.logo_path} />}
                />
              ),
            )}
          </IntegrationGroup>
        )}
      </LoadState>
      {can(store, "crm:read") && can(store, "crm:manage") && (
        <CommunicationsIntegrations store={store} />
      )}
      {general && <BigDataCorpSettings tenant={tenantId} />}
    </>
  );
}
