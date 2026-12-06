"use client";
import { useState } from "react";
import { Button } from "@/components/arc/button/button";
import { Select } from "@/components/arc/select/select";
import { Badge } from "@/components/arc/badge/badge";
import { Alert } from "@/components/arc/alert/alert";
import { SortableDataTable } from "@/components/arc/sortable-data-table/sortable-data-table";
import { WebhookMonitor } from "./webhook-monitor";
import { ConnectionScope } from "./connection-scope";
import { resourceName } from "./erp-resource-names";
import { useResource, useMutation } from "@/hooks/use-resource";
import {
  PageHeading,
  Section,
  LoadState,
  NothingHere,
  SaveState,
  StatusBadge,
} from "./ui";
import {
  type Connection,
  type IntegrationStream,
  type IntegrationStreamSummary,
  type IntegrationWebhooks,
  formatDate,
} from "./types";
import s from "./workspace.module.css";

type StreamGroup = "fiscal_files" | "price_items";
const isGroup = (resource: string): resource is StreamGroup =>
  resource === "fiscal_files" || resource === "price_items";
const number = new Intl.NumberFormat("pt-BR");
type HealthRow = IntegrationStream &
  Partial<IntegrationStreamSummary> & { display_name: string };
function progress(row: HealthRow) {
  if (!isGroup(row.resource) || row.stream_count == null) return null;
  const parts = [
    `${number.format(row.completed_count ?? 0)} de ${number.format(row.stream_count)} concluídos`,
  ];
  if (row.without_xml_count)
    parts.push(`${number.format(row.without_xml_count)} sem XML`);
  if (row.pending_count)
    parts.push(`${number.format(row.pending_count)} pendentes`);
  if (row.running_count)
    parts.push(`${number.format(row.running_count)} em execução`);
  if (row.failed_count)
    parts.push(`${number.format(row.failed_count)} com falha`);
  if (row.warning_count)
    parts.push(`${number.format(row.warning_count)} com pendências`);
  return parts.join(" · ");
}
const importErrors: Record<string, string> = {
  http_400: "O ERP rejeitou a solicitação",
  http_403: "Acesso não autorizado pelo ERP",
  http_404: "Dados não encontrados no ERP",
  invalid_json: "Resposta inválida do ERP",
  invoice_xml_unavailable: "XML da nota indisponível no ERP",
  invoice_cancel_xml_unavailable: "XML de cancelamento indisponível no ERP",
  rate_limited: "Limite de requisições do ERP",
  throttle_busy: "Controle de tráfego do ERP",
  access_rejected: "Reconecte a conta do ERP",
  refresh_rejected: "Reconecte a conta do ERP",
  invalid_credentials: "Reconecte a conta do ERP",
};

function importDetail(row: HealthRow) {
  if (row.resource === "fiscal_files") return null;
  if (row.error || row.failed_count)
    return (row.error && importErrors[row.error]) || "A última tentativa falhou";
  if (row.status === "completed_without_xml")
    return row.resource.startsWith("invoice_cancel_xml:")
      ? "O evento de cancelamento não possui XML"
      : "Nota fiscal não encontrada no DFe";
  return "Sem erro";
}

function ConnectionHealth({
  storeId,
  connection,
  onReload,
}: {
  storeId: string;
  connection: Connection;
  onReload: () => Promise<void>;
}) {
  const [summaryCursor, setSummaryCursor] = useState("");
  const [detailCursor, setDetailCursor] = useState("");
  const [group, setGroup] = useState<StreamGroup | null>(null);
  const [issuesOnly, setIssuesOnly] = useState(false);
  const base = `/stores/${storeId}/connections/${connection.id}`;
  const summary = useResource<{
    items: IntegrationStreamSummary[];
    next_cursor: string | null;
    rate_limit: { blocked_until: string | null };
  }>(
    `${base}/streams/summary?limit=100&order=status${summaryCursor ? "&after=" + encodeURIComponent(summaryCursor) : ""}`,
    30000,
  );
  const details = useResource<{
    items: IntegrationStream[];
    next_cursor: string | null;
  }>(
    group
      ? `${base}/streams?limit=25&order=status&enabled_only=true&group=${group}&issues_only=${issuesOnly}${detailCursor ? "&after=" + encodeURIComponent(detailCursor) : ""}`
      : null,
    30000,
  );
  const streams = group ? details : summary;
  const cursor = group ? detailCursor : summaryCursor;
  const setCursor = group ? setDetailCursor : setSummaryCursor;
  const rows: HealthRow[] = (streams.data?.items || []).map((row) => ({
    ...row,
    display_name: resourceName(row.resource),
  }));
  function openGroup(resource: StreamGroup) {
    setDetailCursor("");
    setIssuesOnly(false);
    setGroup(resource);
  }
  const webhooks = useResource<IntegrationWebhooks>(base + "/webhooks", 30000);
  const mutation = useMutation(async () => {
    await Promise.all([
      onReload(),
      summary.reload(),
      details.reload(),
      webhooks.reload(),
    ]);
  });
  const connected = connection.status === "connected";
  return (
    <>
      <Section
        title={connection.branch_name || "Conexão Varejonline"}
        action={
          <StatusBadge
            status={connection.paused ? "paused" : connection.status}
          />
        }
      >
        <SaveState {...mutation} />
        <p>
          Última atualização:{" "}
          {connection.last_sync
            ? formatDate(connection.last_sync)
            : "A primeira importação ainda não terminou"}
          .
        </p>
        {summary.data?.rate_limit.blocked_until && (
          <Alert tone="warning" title="Pausa temporária pelo limite do ERP">
            {connection.paused
              ? "Limite vigente até "
              : "Retomada automática a partir de "}
            {formatDate(summary.data.rate_limit.blocked_until)}.
          </Alert>
        )}
        {!connected && (
          <Alert
            tone="warning"
            title="Conclua a conexão na página de integrações"
          >
            Autorize a conta e selecione a loja para iniciar a importação.
          </Alert>
        )}
        {connected && (
          <div className={s.actions}>
            {connection.provider === "varejonline" && (
              <ConnectionScope
                storeId={storeId}
                configured={connection.config?.resources}
                pending={mutation.pending}
                error={mutation.error}
                onOpen={mutation.clear}
                onSave={async (resources) => {
                  const saved = await mutation.execute(
                    base,
                    { resources },
                    "PATCH",
                  );
                  if (saved) {
                    setGroup(null);
                    setSummaryCursor("");
                  }
                  return saved;
                }}
              />
            )}
            <Button
              variant="secondary"
              loading={mutation.pending}
              disabled={connection.paused}
              onClick={() => mutation.execute(base + "/sync", {})}
            >
              Sincronizar agora
            </Button>
            <Button
              variant="ghost"
              loading={mutation.pending}
              onClick={() =>
                mutation.execute(base, { paused: !connection.paused }, "PATCH")
              }
            >
              {connection.paused ? "Retomar importação" : "Pausar importação"}
            </Button>
          </div>
        )}
      </Section>
      <Section title="Webhooks">
        <LoadState
          error={webhooks.error}
          loading={!webhooks.data && webhooks.loading}
          retry={webhooks.reload}
        >
          {webhooks.data && (
            <>
              <WebhookMonitor data={webhooks.data} />
              {webhooks.data.configured &&
              connected &&
              (webhooks.data.inbox.failed ||
                webhooks.data.subscriptions.some(
                  (x) => x.status === "failed",
                )) ? (
                <Button
                  variant="secondary"
                  loading={mutation.pending}
                  onClick={() => mutation.execute(base + "/webhooks/retry", {})}
                >
                  Tentar atualizações novamente
                </Button>
              ) : null}
            </>
          )}
        </LoadState>
      </Section>
      <Section
        title={group ? resourceName(group) : "Importações"}
        description={
          group
            ? "Detalhes por arquivo ou tabela."
            : "Situação de cada conjunto de dados. Atualização automática a cada 30 segundos."
        }
        action={
          group ? (
            <Button variant="ghost" onClick={() => setGroup(null)}>
              Voltar ao resumo
            </Button>
          ) : undefined
        }
      >
        <LoadState
          error={streams.error}
          loading={!streams.data && streams.loading}
          retry={streams.reload}
        >
          {group && (
            <div className={s.actions}>
              <Select
                label="Mostrar"
                value={issuesOnly ? "issues" : "all"}
                onValueChange={(value) => {
                  setIssuesOnly(value === "issues");
                  setDetailCursor("");
                }}
                options={[
                  { value: "all", label: "Todos" },
                  { value: "issues", label: "Com pendências" },
                ]}
              />
            </div>
          )}
          <div className={s.table}>
            <SortableDataTable
              rowKey="id"
              caption={group ? "Detalhes da importação" : "Importações do ERP"}
              rows={rows}
              defaultSort={{ key: "status_order", direction: "asc" }}
              emptyMessage={
                issuesOnly && group
                  ? "Nenhuma pendência encontrada"
                  : "Nenhuma importação iniciada"
              }
              columns={[
                {
                  key: "display_name",
                  label: "Dados",
                  render: (v, row) => (
                    <span className={s.healthResource}>
                      {String(v)}
                      {progress(row) && <small>{progress(row)}</small>}
                    </span>
                  ),
                },
                {
                  key: "status_order",
                  label: "Situação",
                  render: (_, row) =>
                    !group && isGroup(row.resource) && row.failed_count ? (
                      <Badge tone="danger" size="lg" dot>
                        Com falhas
                      </Badge>
                    ) : (
                      <StatusBadge status={row.status} />
                    ),
                },
                {
                  key: "last_success_at",
                  label: "Última atualização",
                  render: (v, row) =>
                    v
                      ? formatDate(String(v))
                      : row.status === "completed_without_xml"
                        ? "—"
                        : "Aguardando",
                },
                { key: "rows", label: "Registros", numeric: true },
                {
                  key: "quarantine_count",
                  label: "Para revisar",
                  numeric: true,
                },
                {
                  key: "error",
                  label: "Detalhes",
                  render: (_, row) => (
                    <span className={s.healthResource}>
                      {importDetail(row)}
                      {row.next_retry_at && (
                        <small>
                          {Date.parse(row.next_retry_at) > Date.now()
                            ? `Nova tentativa automática a partir de ${formatDate(row.next_retry_at)}`
                            : "Aguardando nova tentativa automática"}
                        </small>
                      )}
                      {!group && isGroup(row.resource) && (
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => openGroup(row.resource as StreamGroup)}
                        >
                          {row.resource === "fiscal_files"
                            ? "Ver arquivos"
                            : "Ver tabelas"}
                        </Button>
                      )}
                    </span>
                  ),
                },
              ]}
            />
          </div>
          <div className={s.actions}>
            {cursor && (
              <Button variant="ghost" onClick={() => setCursor("")}>
                Voltar ao início
              </Button>
            )}
            {streams.data?.next_cursor && (
              <Button
                variant="secondary"
                onClick={() => setCursor(streams.data!.next_cursor!)}
              >
                {group ? "Próximos itens" : "Mais importações"}
              </Button>
            )}
          </div>
        </LoadState>
      </Section>
    </>
  );
}
export function IntegrationHealth({
  storeId,
  onManage,
}: {
  storeId: string;
  onManage: () => void;
}) {
  const connections = useResource<Connection[]>(
      `/stores/${storeId}/connections`,
      30000,
    ),
    [selected, setSelected] = useState("");
  const configuredConnections = (connections.data || []).filter((c) =>
    Boolean(c.branch_id),
  );
  const current =
    configuredConnections.find((c) => c.id === selected) ||
    configuredConnections[0];
  return (
    <>
      <PageHeading
        title="Saúde das integrações"
        description="Acompanhe as importações e resolva falhas de atualização."
        action={
          <Button
            variant="secondary"
            aria-label="Gerenciar integrações"
            onClick={onManage}
          >
            Gerenciar
          </Button>
        }
      />
      <LoadState
        error={connections.error}
        loading={!connections.data && connections.loading}
        retry={connections.reload}
      >
        {current ? (
          <>
            {configuredConnections.length > 1 && (
              <Select
                label="Conexão"
                value={current.id}
                onValueChange={setSelected}
                options={configuredConnections.map((c, i) => ({
                  value: c.id,
                  label: `${c.provider === "varejonline" ? "Varejonline" : c.provider} · ${c.branch_name || `Conta ${i + 1}`}`,
                }))}
              />
            )}
            <ConnectionHealth
              key={current.id}
              storeId={storeId}
              connection={current}
              onReload={connections.reload}
            />
          </>
        ) : (
          connections.data && (
            <NothingHere
              title="Nenhuma integração conectada"
              description="Conecte seu ERP para acompanhar as atualizações da loja."
              action={<Button onClick={onManage}>Ver integrações</Button>}
            />
          )
        )}
      </LoadState>
    </>
  );
}
