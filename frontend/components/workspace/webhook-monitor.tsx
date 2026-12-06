"use client";

import { useId, useState } from "react";
import { Button } from "@/components/arc/button/button";
import { Badge } from "@/components/arc/badge/badge";
import { Alert } from "@/components/arc/alert/alert";
import { MetricCard } from "@/components/arc/metric-card/metric-card";
import { SortableDataTable } from "@/components/arc/sortable-data-table/sortable-data-table";
import { ContextHelp } from "@/components/system/blocks";
import { StatusBadge } from "./ui";
import { formatDate, type IntegrationWebhooks } from "./types";
import s from "./workspace.module.css";

const events: Record<string, string> = {
  PRODUTOS: "Produtos",
  TERCEIROS: "Clientes e fornecedores",
  TABELAPRECOPRODUTO: "Preços",
  PEDIDOCOMPRA: "Compras",
  ORCAMENTO: "Orçamentos",
  PEDIDO: "Vendas",
  LOTE_PEDIDO: "Lotes de vendas",
  NOTAFISCAL: "Notas fiscais",
  NOTAFISCALSERVICO: "Notas de serviços",
  BAIXAPARCELAPAGAR: "Baixas a pagar",
  BAIXAPARCELARECEBER: "Baixas a receber",
  ACAOPROMOCIONAL: "Promoções",
  VOUCHERS: "Vales",
  ENTRADA: "Entradas de estoque",
  SAIDA: "Saídas de estoque",
};
const reasons: Record<string, string> = {
  invalid_notification: "Formato da notificação inválido",
  invalid_object: "Endereço do objeto inválido",
  invalid_event_type: "Tipo de evento não permitido",
  contract_mismatch: "Contrato ou evento divergente",
  unsupported_media_type: "Formato HTTP não suportado",
  body_too_large: "Notificação acima do limite de tamanho",
};
const number = new Intl.NumberFormat("pt-BR");
type Subscription = IntegrationWebhooks["subscriptions"][number];
function delivery(row: Subscription) {
  const accepted = row.traffic.last_accepted_at || row.last_received_at;
  const rejected = row.traffic.last_rejected_at;
  if (rejected && (!accepted || rejected >= accepted))
    return { label: "Recusando", tone: "danger" as const, order: 0 };
  if (row.processing.failed)
    return {
      label: accepted ? "Recebendo" : "Sem chamadas",
      tone: "neutral" as const,
      order: 1,
    };
  if (accepted)
    return { label: "Recebendo", tone: "success" as const, order: 3 };
  if (row.traffic.ignored)
    return { label: "Ignorando", tone: "neutral" as const, order: 4 };
  return { label: "Sem chamadas", tone: "neutral" as const, order: 2 };
}
function processingError(code: string) {
  if (code === "http_403") return "ERP não autorizou a consulta";
  if (code === "http_404") return "Objeto não encontrado no ERP";
  if (code === "rate_limited" || code === "throttle_busy")
    return "Nova tentativa agendada pelo limite do ERP";
  return "Falha na consulta ao ERP";
}

export function WebhookMonitor({ data }: { data: IntegrationWebhooks }) {
  const [expanded, setExpanded] = useState(false);
  const detailsId = useId();
  const active = data.subscriptions.filter(
    (row) => row.status === "active",
  ).length;
  const rows = data.subscriptions.map((row) => ({
    ...row,
    event_label: events[row.event] || "Evento do ERP",
    delivery_order: row.status === "failed" ? 0 : delivery(row).order,
  }));
  return (
    <>
      {!data.configured && (
        <Alert tone="warning" title="Webhooks aguardando configuração">
          As importações periódicas continuam disponíveis.
        </Alert>
      )}
      <div className={s.healthToolbar}>
        <Badge tone="neutral">
          {active} de {rows.length} contratos ativos
        </Badge>
        <ContextHelp
          label="monitoramento dos webhooks"
          summary="Contrato ativo não confirma entrega. Acompanhe chamadas, recusas e processamento separadamente."
        >
          <p>
            Uma chamada aceita entra na fila durável. Só a consulta autenticada
            ao ERP atualiza os dados da loja.
          </p>
          <p>
            As contagens incluem chamadas com o segredo correto de um contrato
            conhecido. URLs desconhecidas não são atribuídas à loja. Corpos de
            requisição e segredos não são guardados nestas métricas.
          </p>
          <p>
            {data.traffic.since
              ? `Contagem iniciada em ${formatDate(data.traffic.since)}.`
              : "A contagem começa na primeira chamada após a ativação deste monitor; não inclui chamadas anteriores."}
          </p>
          <p>
            Uma mesma notificação pode ser reenviada. A fila agrupa atualizações
            do mesmo objeto, por isso a quantidade de objetos pode diferir da
            quantidade de chamadas.
          </p>
        </ContextHelp>
      </div>
      <div className={s.healthMetrics}>
        <MetricCard
          locale="pt-BR"
          label="Chamadas monitoradas"
          value={data.traffic.received}
          context={`${number.format(data.traffic.accepted)} aceitas · ${number.format(data.traffic.ignored)} ignoradas`}
          decimals={0}
          variant="inline"
        />
        <MetricCard
          locale="pt-BR"
          label="Recusadas"
          value={data.traffic.rejected}
          context={
            data.traffic.last_rejected_at
              ? `Última: ${formatDate(data.traffic.last_rejected_at)}`
              : "Sem recusas registradas"
          }
          decimals={0}
          variant="inline"
        />
        <MetricCard
          locale="pt-BR"
          label="Objetos na fila"
          value={(data.inbox.pending || 0) + (data.inbox.running || 0)}
          context={`${number.format(data.inbox.running || 0)} em processamento`}
          decimals={0}
          variant="inline"
        />
        <MetricCard
          locale="pt-BR"
          label="Falhas de processamento"
          value={data.inbox.failed || 0}
          context={
            data.inbox.failed ? "Reenvio disponível" : "Sem falhas pendentes"
          }
          decimals={0}
          variant="inline"
        />
      </div>
      <Button
        variant="ghost"
        aria-expanded={expanded}
        aria-controls={detailsId}
        onClick={() => setExpanded(!expanded)}
      >
        {expanded ? "Ocultar eventos" : "Ver eventos e contratos"}
      </Button>
      <div id={detailsId} className={s.table} hidden={!expanded}>
        <SortableDataTable
          rowKey="id"
          rows={rows}
          caption="Monitoramento dos webhooks"
          emptyMessage="Nenhum contrato de webhook configurado"
          defaultSort={{ key: "delivery_order", direction: "asc" }}
          columns={[
            { key: "event_label", label: "Evento" },
            {
              key: "status",
              label: "Contrato",
              render: (value) => <StatusBadge status={String(value)} />,
            },
            {
              key: "delivery_order",
              label: "Recebimento",
              render: (_, row) => {
                const state = delivery(row);
                return (
                  <span className={s.healthResource}>
                    <Badge tone={state.tone} dot>
                      {state.label}
                    </Badge>
                    <small>
                      {number.format(row.traffic.accepted)} aceitas ·{" "}
                      {number.format(row.traffic.rejected)} recusadas
                    </small>
                  </span>
                );
              },
            },
            {
              key: "processing",
              label: "Processamento",
              sortable: false,
              render: (_, row) => (
                <span className={s.healthResource}>
                  {row.processing.failed ? (
                    <Badge tone="danger" dot>
                      {number.format(row.processing.failed)} com falha
                    </Badge>
                  ) : row.processing.running ? (
                    <Badge tone="info" dot>
                      Em execução
                    </Badge>
                  ) : row.processing.pending ? (
                    <Badge tone="warning" dot>
                      Na fila
                    </Badge>
                  ) : row.processing.last_processed_at ? (
                    <Badge tone="success" dot>
                      Processado
                    </Badge>
                  ) : (
                    <Badge tone="neutral">Aguardando</Badge>
                  )}
                  {!!(
                    (row.processing.pending || 0) +
                    (row.processing.running || 0)
                  ) && (
                    <small>
                      {number.format(
                        (row.processing.pending || 0) +
                          (row.processing.running || 0),
                      )}{" "}
                      objetos na fila
                    </small>
                  )}
                  {row.processing.last_processed_at && (
                    <small>
                      Último: {formatDate(row.processing.last_processed_at)}
                    </small>
                  )}
                  {row.processing.error && (
                    <small>{processingError(row.processing.error)}</small>
                  )}
                  {row.processing.next_retry_at && (
                    <small>
                      Nova tentativa: {formatDate(row.processing.next_retry_at)}
                    </small>
                  )}
                </span>
              ),
            },
            {
              key: "traffic",
              label: "Última chamada",
              sortable: false,
              render: (_, row) => (
                <span className={s.healthResource}>
                  {row.traffic.last_attempt_at
                    ? formatDate(row.traffic.last_attempt_at)
                    : "Nenhuma chamada monitorada"}
                  {row.traffic.last_rejected_at && (
                    <small>
                      Última recusa: {formatDate(row.traffic.last_rejected_at)}{" "}
                      · HTTP {row.traffic.last_rejection_status} ·{" "}
                      {reasons[row.traffic.last_rejection_code || ""] ||
                        "Notificação recusada"}
                    </small>
                  )}
                </span>
              ),
            },
          ]}
        />
      </div>
    </>
  );
}
