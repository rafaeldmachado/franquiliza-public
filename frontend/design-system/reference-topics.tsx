"use client";
import { WalletCards, PackageSearch } from "lucide-react";
import { EmptyState } from "@/components/arc/empty-state/empty-state";
import {
  LineChart,
  type LineChartDatum,
} from "@/components/arc/line-chart/line-chart";
import { SortableDataTable } from "@/components/arc/sortable-data-table/sortable-data-table";
import {
  AnalysisGrid,
  Breakdown,
  DataPanel,
  StatusValue,
} from "@/components/system/blocks";
import type { SavedDateRange } from "@/components/system/date-range-filter";
import data from "./reference-data.json";
const money = (value: number) =>
  value.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
const compact = (value: number) =>
  value.toLocaleString("pt-BR", {
    notation: "compact",
    maximumFractionDigits: 1,
  });
const dateLabel = (day: string) => `${day.slice(8, 10)}/${day.slice(5, 7)}`;
const inRange = (range: SavedDateRange, day: string) =>
  day >= range.start && day <= range.end;
function points<T extends { date: string }>(
  rows: T[],
  values: (row: T) => Record<string, number | undefined>,
): LineChartDatum[] {
  return rows.map((row, index) => ({
    key: row.date,
    label: dateLabel(row.date),
    axisLabel:
      index % Math.max(1, Math.ceil(rows.length / 6)) === 0 ||
      index === rows.length - 1
        ? dateLabel(row.date)
        : undefined,
    values: values(row),
  }));
}
const bankHelp =
  "Saldo escriturado reconstruído a partir do histórico completo informado pelo proprietário, com saldo inicial zero antes do primeiro lançamento. Não é confirmação do saldo disponível do banco; bloqueios e limite de crédito ficam separados.";

export function FinanceReference({
  range,
  capital = false,
}: {
  range: SavedDateRange;
  capital?: boolean;
}) {
  const finance = data.finance;
  const historical = finance.daily.filter((row) => inRange(range, row.date));
  const projection = finance.exposure.filter((row) => inRange(range, row.date));
  const agenda = finance.agenda.filter((row) => inRange(range, row.date));
  const actual = historical.length > 0;
  const datedPosition = range.end >= finance.as_of;
  return (
    <AnalysisGrid>
      {capital && (
        <DataPanel
          title="Caixa + receber − pagar"
          span="full"
          metric={
            datedPosition
              ? finance.working_capital == null
                ? "Carteira parcial"
                : money(finance.working_capital)
              : "Posição histórica não conciliada"
          }
          detail={`Referência: ${dateLabel(finance.as_of)} · ${finance.unknown_customer_balances + finance.unknown_payable_balances} títulos sem saldo residual explícito`}
          help="Caixa escriturado reconstruído + saldo conhecido de clientes e parcelas líquidas futuras de cartão − principal de títulos a pagar não baixados. A carteira não foi conciliada com o banco. Não se retroage a situação atual dos títulos para criar saldos históricos."
        >
          {datedPosition && (
            <Breakdown
              rows={[
                {
                  label: "Caixa escriturado",
                  value: finance.booked_balance,
                  formatted: money(finance.booked_balance),
                  color: "var(--fq-chart-primary)",
                },
                {
                  label: "Recebíveis conhecidos e agenda de cartão",
                  value: finance.receivables,
                  formatted: money(finance.receivables),
                  color: "var(--fq-chart-secondary)",
                },
                {
                  label: "Principal de títulos a pagar não baixados",
                  value: finance.payables,
                  formatted: money(finance.payables),
                  color: "var(--fq-chart-tertiary)",
                },
              ]}
            />
          )}
        </DataPanel>
      )}
      {projection.length > 0 && (
        <DataPanel
          title="Exposição de caixa"
          span={actual ? "half" : "full"}
          metric={money(
            Math.min(...projection.map((row) => row.without_sales)),
          )}
          detail="Menor saldo previsto · sem novas vendas"
          help="A agenda usa as datas de liquidação das parcelas, líquidas de taxas. Novas vendas usam a mediana de oito dias equivalentes e o mix observado de meios/prazos. Vendas novas no crédito não são caixa imediato. Os títulos ainda não foram conciliados com o extrato."
        >
          <LineChart
            label="Cenários de caixa no período"
            data={points(projection, (row) => ({
              without: row.without_sales,
              with: row.with_sales,
            }))}
            series={[
              {
                key: "without",
                label: "Sem novas vendas",
                color: "var(--fq-chart-primary)",
                dashed: true,
              },
              {
                key: "with",
                label: "Com vendas projetadas",
                color: "var(--fq-chart-secondary)",
                dashed: true,
                area: false,
              },
            ]}
            height={224}
            formatValue={money}
            formatTick={compact}
            curve="linear"
          />
        </DataPanel>
      )}
      {actual && (
        <DataPanel
          title="Saldo escriturado do banco"
          span={projection.length ? "half" : "full"}
          metric={money(historical.at(-1)!.balance)}
          detail="Reconstruído pelo histórico de transações"
          help={bankHelp}
        >
          <LineChart
            label="Saldo bancário reconstruído no período"
            data={points(historical, (row) => ({ balance: row.balance }))}
            series={[
              {
                key: "balance",
                label: "Saldo escriturado",
                color: "var(--fq-chart-primary)",
              },
            ]}
            height={224}
            formatValue={money}
            formatTick={compact}
            curve="linear"
          />
        </DataPanel>
      )}
      {!actual && !projection.length && (
        <DataPanel title="Caixa no período" span="full">
          <EmptyState
            title="Sem observações neste período"
            description="Escolha um período coberto pelo histórico ou pela projeção de sete dias."
            icon={<WalletCards size={20} />}
          />
        </DataPanel>
      )}
      {actual && (
        <DataPanel
          title="Entradas e saídas do banco"
          metric={money(
            historical.reduce(
              (sum, row) => sum + row.incoming - row.outgoing,
              0,
            ),
          )}
          detail="Movimento líquido no período"
          help="Créditos e débitos efetivamente registrados no Banco Inter, sem somar novamente os pagamentos do ERP."
        >
          <LineChart
            label="Entradas e saídas bancárias"
            data={points(historical, (row) => ({
              incoming: row.incoming,
              outgoing: row.outgoing,
            }))}
            series={[
              {
                key: "incoming",
                label: "Entradas",
                color: "var(--fq-chart-secondary)",
              },
              {
                key: "outgoing",
                label: "Saídas",
                color: "var(--fq-chart-tertiary)",
                area: false,
              },
            ]}
            height={210}
            formatValue={money}
            formatTick={compact}
          />
        </DataPanel>
      )}
      <DataPanel
        title="Agenda de recebimentos e pagamentos"
        span={actual ? "half" : "full"}
        help="Vencimentos de títulos não baixados e parcelas líquidas futuras de cartão. Agenda contratual, não movimentos bancários confirmados. A data filtra os vencimentos mostrados."
      >
        <LineChart
          label="Agenda financeira no período"
          data={points(agenda, (row) => ({
            ar: row.receivable,
            ap: row.payable,
          }))}
          series={[
            {
              key: "ar",
              label: "A receber",
              color: "var(--fq-chart-secondary)",
            },
            {
              key: "ap",
              label: "A pagar",
              color: "var(--fq-chart-tertiary)",
              area: false,
            },
          ]}
          height={210}
          formatValue={money}
          formatTick={compact}
          curve="linear"
        />
      </DataPanel>
    </AnalysisGrid>
  );
}

export function InventoryReference({
  range,
  costs = false,
}: {
  range: SavedDateRange;
  costs?: boolean;
}) {
  const inventory = data.inventory;
  const daily = inventory.daily.filter((row) => inRange(range, row.date));
  const current = daily.at(-1);
  const colors: Record<string, string> = {
    healthy: "var(--success)",
    old: "var(--warning)",
    slow: "var(--fq-chart-tertiary)",
    excess: "var(--fq-chart-primary)",
    unknown: "var(--text-muted)",
  };
  const labels: Record<string, string> = {
    healthy: "Dentro da política",
    old: "Idade elevada",
    slow: "Sem giro recente",
    excess: "Cobertura excessiva",
    unknown: "Histórico insuficiente",
  };
  return (
    <AnalysisGrid>
      <DataPanel
        title="Saúde do estoque no período"
        metric={
          current?.health != null
            ? `${current.health.toLocaleString("pt-BR")}%`
            : "Sem posição no período"
        }
        detail={
          current
            ? `${dateLabel(current.date)} · ${current.basis === "observed_sku_snapshot" ? "snapshot por SKU" : "reconstrução por movimentos"}`
            : undefined
        }
        help="Valor saudável / valor positivo do estoque a custo referencial. Idade estimada por FIFO, demanda por SKU/unidade e cobertura são avaliadas separadamente. Histórico insuficiente fica explícito. Posições anteriores ao snapshot são reconstruções não conciliadas; custo histórico usa referência atual."
      >
        <LineChart
          label="Saúde estimada do estoque"
          data={points(daily, (row) => ({ health: row.health ?? undefined }))}
          series={[
            {
              key: "health",
              label: "Saúde por valor",
              color: "var(--fq-chart-secondary)",
              dashed: true,
            },
          ]}
          height={224}
          formatValue={(value) => `${value.toLocaleString("pt-BR")}%`}
          formatTick={(value) => `${value}%`}
          curve="linear"
        />
      </DataPanel>
      <DataPanel
        title="Qualidade do estoque por valor"
        metric={
          current
            ? costs
              ? money(current.positive_value)
              : `${current.positive_positions.toLocaleString("pt-BR")} SKUs com saldo`
            : undefined
        }
        detail="Ponderado pelo valor do estoque positivo"
      >
        {current ? (
          <Breakdown
            rows={Object.entries(current.buckets).map(([key, value]) => ({
              label: labels[key],
              value,
              formatted: costs
                ? money(value)
                : `${((value / current.positive_value) * 100).toLocaleString("pt-BR", { maximumFractionDigits: 1 })}%`,
              color: colors[key],
            }))}
          />
        ) : (
          <EmptyState
            title="Sem posição no período"
            description="Amplie o período para consultar a evidência disponível."
            icon={<PackageSearch size={20} />}
          />
        )}
      </DataPanel>
      <DataPanel
        title="Integridade da posição"
        metric={
          current
            ? `${current.negative_positions} posições negativas`
            : undefined
        }
        help="Saldos negativos são preservados e tratados como divergências. Não entram como peso negativo no percentual de saúde. A observação é física; reservas e disponibilidade não foram informadas e não são inventadas."
      >
        {current && (
          <>
            <StatusValue
              tone={current.negative_positions ? "warning" : "positive"}
            >
              {current.negative_positions
                ? "Conferir divergências de saldo"
                : "Nenhuma posição negativa"}
            </StatusValue>
            <Breakdown
              rows={[
                {
                  label: "Posições observadas",
                  value: current.positions,
                  formatted: current.positions.toLocaleString("pt-BR"),
                },
                {
                  label: "Posições com estoque positivo",
                  value: current.positive_positions,
                  formatted: current.positive_positions.toLocaleString("pt-BR"),
                },
                {
                  label: "Sem custo informado",
                  value: current.unknown_cost_positions,
                  formatted:
                    current.unknown_cost_positions.toLocaleString("pt-BR"),
                },
              ]}
            />
          </>
        )}
      </DataPanel>
      <DataPanel
        title="Cobertura histórica observada"
        help="O storefront guarda o maior saldo positivo do dia por referência e variante. Este gráfico conta grupos com saldo positivo; não transforma máximos em fechamento nem distribui agregados entre SKUs."
      >
        <LineChart
          label="Grupos com saldo positivo observado"
          data={points(
            inventory.group_daily_max.filter((row) => inRange(range, row.date)),
            (row) => ({ groups: row.groups }),
          )}
          series={[
            {
              key: "groups",
              label: "Grupos observados",
              color: "var(--fq-chart-tertiary)",
            },
          ]}
          height={210}
          curve="linear"
        />
      </DataPanel>
      <DataPanel
        title="Maiores posições atuais por valor"
        span="full"
        help="Snapshot atual por SKU e unidade. Não soma peças, pares, conjuntos e outras unidades como se fossem equivalentes. Lista de referência; não se retroage a composição atual para preencher tamanhos ou variantes ausentes."
      >
        {range.end >= inventory.current.date ? (
          <SortableDataTable
            rows={inventory.current.top}
            rowKey="product"
            caption="Posições atuais de estoque"
            minWidth={640}
            columns={[
              {
                key: "product",
                label: "Produto",
                render: (_, row) => `Produto ${row.product}`,
              },
              { key: "unit", label: "Unidade" },
              { key: "quantity", label: "Quantidade", numeric: true },
              ...(costs
                ? [
                    {
                      key: "value",
                      label: "Valor referencial",
                      numeric: true,
                      render: (
                        _: unknown,
                        row: (typeof inventory.current.top)[number],
                      ) => money(row.value),
                    },
                  ]
                : []),
              { key: "age", label: "Idade FIFO (dias)", numeric: true },
              {
                key: "bucket",
                label: "Condição",
                render: (_, row) => labels[row.bucket],
              },
            ]}
          />
        ) : (
          <EmptyState
            title="Detalhe por SKU disponível no snapshot atual"
            description="O período anterior mostra a reconstrução agregada e as observações históricas disponíveis."
            icon={<PackageSearch size={20} />}
          />
        )}
      </DataPanel>
    </AnalysisGrid>
  );
}
