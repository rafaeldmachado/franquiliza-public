"use client";

import { useMemo, useState } from "react";
import {
  BarChart3,
  BookOpen,
  Clock3,
  Users,
  Store,
  Layers3,
} from "lucide-react";
import { Badge } from "@/components/arc/badge/badge";
import { Button } from "@/components/arc/button/button";
import { Card } from "@/components/arc/card/card";
import { IntegrationGroup, IntegrationLogo } from "@/components/workspace/integration-catalog";
import { EmptyState } from "@/components/arc/empty-state/empty-state";
import {
  LineChart,
  type LineChartDatum,
} from "@/components/arc/line-chart/line-chart";
import { MetricCard } from "@/components/arc/metric-card/metric-card";
import { Input } from "@/components/arc/input/input";
import { SearchField } from "@/components/arc/search-field/search-field";
import { Skeleton } from "@/components/arc/skeleton/skeleton";
import { SortableDataTable } from "@/components/arc/sortable-data-table/sortable-data-table";
import {
  Workspace,
  AnalysisGrid,
  Breakdown,
  ContextHelp,
  DataPanel,
  FilterBar,
  FilterSelect,
  KpiTabs,
  StatusValue,
  type KpiTab,
} from "@/components/system";
import {
  DateRangeFilter,
  dateRangeSummary,
  useSavedDateRange,
} from "@/components/system/date-range-filter";
import { queryReferencePeriod } from "./reference-query";
import { FinanceReference, InventoryReference } from "./reference-topics";
import data from "./reference-data.json";
import styles from "./workbench.module.css";

const money = (n: number) =>
  n.toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
const integer = (n: number) => n.toLocaleString("pt-BR");
const percent = (n: number) =>
  `${n.toLocaleString("pt-BR", { maximumFractionDigits: 1 })}%`;
const dayLabel = (s: string) => `${s.slice(8, 10)}/${s.slice(5, 7)}`;
const compact = (n: number) =>
  n.toLocaleString("pt-BR", { notation: "compact", maximumFractionDigits: 1 });
const destinations = [
  { id: "dashboard", label: "Dashboard", icon: <BarChart3 /> },
  { id: "queue", label: "Lista da vez", icon: <Clock3 /> },
  { id: "customers", label: "Clientes", icon: <Users /> },
  { id: "system", label: "Sistema visual", icon: <Layers3 /> },
];
const titles: Record<string, string> = {
  dashboard: "Dashboard",
  queue: "Lista da vez",
  customers: "Clientes",
  system: "Sistema visual",
};
const mtd = queryReferencePeriod(
  data.orderFacts,
  data.firstPurchases,
  data.periods.this_month.start,
  data.periods.this_month.end,
);
const series = [
  {
    key: "value",
    label: "Vendas",
    color: "var(--fq-chart-primary)",
    area: true,
  },
];
const toPoints = (
  daily: typeof mtd.daily,
  cumulative = false,
): LineChartDatum[] =>
  daily.map((p, i) => ({
    key: p.date,
    label: dayLabel(p.date),
    axisLabel:
      i % Math.max(1, Math.ceil(daily.length / 6)) === 0 ||
      i === daily.length - 1
        ? dayLabel(p.date)
        : undefined,
    values: { value: cumulative ? p.cumulative : p.revenue },
  }));
const intraday: LineChartDatum[] = data.intraday.map((point, i) => ({
  key: point.hour,
  label: point.hour,
  axisLabel: i % 3 === 0 ? point.hour : undefined,
  values: { value: point.value },
}));
const bankBasis =
  "Saldo escriturado reconstruído pelo histórico completo de transações. Pressupõe saldo inicial zero antes do primeiro lançamento; não é o saldo disponível confirmado pelo banco.";

export function DesignWorkbench() {
  const [screen, setScreen] = useState("dashboard");
  const [role, setRole] = useState("manager");
  const [tab, setTab] = useState("sales");
  const clock =
    tab === "inventory" && screen === "dashboard"
      ? data.inventory.current.date
      : data.clock;
  const [range, setRange] = useSavedDateRange(
    `workbench/store-01/${screen === "dashboard" ? tab : screen}`,
    clock,
    screen === "dashboard" && tab === "finance" ? "next_7_days" : "this_month",
  );
  const [search, setSearch] = useState("");
  const selected = useMemo(
    () =>
      queryReferencePeriod(
        data.orderFacts,
        data.firstPurchases,
        range.start,
        range.end,
      ),
    [range.start, range.end],
  );
  const finance = data.finance;
  const inventory = data.inventory.current;
  const priorYearStart =
    String(Number(data.clock.slice(0, 4)) - 1) + data.clock.slice(4, 7) + "-01";
  const priorYearEnd =
    String(Number(data.clock.slice(0, 4)) - 1) + data.clock.slice(4);
  const previousYear = useMemo(
    () =>
      queryReferencePeriod(
        data.orderFacts,
        data.firstPurchases,
        priorYearStart,
        priorYearEnd,
      ),
    [priorYearStart, priorYearEnd],
  );
  const pageIntraday = useMemo(() => {
    const facts = data.orderFacts.filter((row) => row.day === range.end);
    let total = facts
      .filter((row) => Number(row.hour.slice(0, 2)) < 8)
      .reduce((sum, row) => sum + row.amount, 0);
    return Array.from(
      { length: range.end === data.clock ? 11 : 16 },
      (_, index) => {
        const hour = index + 8;
        total += facts
          .filter((row) => Number(row.hour.slice(0, 2)) === hour)
          .reduce((sum, row) => sum + row.amount, 0);
        return {
          key: String(hour),
          label: `${hour}h`,
          axisLabel: index % 3 === 0 ? `${hour}h` : undefined,
          values: { value: total },
        };
      },
    );
  }, [range.end]);
  const owner = role === "owner";
  const kpis: KpiTab[] = [
    ...(owner
      ? [
          {
            id: "finance",
            label: "Financeiro",
            value: finance.lowest_without_sales,
            prefix: "R$ ",
            decimals: 0,
            context: `${money(finance.lowest_with_sales)} com vendas · 7 dias`,
            tone:
              finance.lowest_without_sales < 0
                ? ("negative" as const)
                : ("positive" as const),
            signalLabel:
              finance.lowest_without_sales < 0 ? "Negativo" : "Positivo",
            trend: {
              label: "Caixa previsto · 7 dias",
              values: finance.exposure.map((row) => row.without_sales),
              estimated: true,
            },
          },
        ]
      : []),
    {
      id: "sales",
      label: "Vendas",
      value: mtd.revenue,
      prefix: "R$ ",
      decimals: 0,
      context: `${money(data.intraday.at(-1)?.value ?? 0)} hoje · mês até 18 nov`,
      trend: {
        label: "Receita diária no mês",
        values: mtd.daily.map((point) => point.revenue),
      },
      tone: mtd.revenue < previousYear.revenue ? "negative" : "neutral",
      signalLabel:
        mtd.revenue < previousYear.revenue ? "Abaixo de 2025" : "Sem meta",
    },
    {
      id: "inventory",
      label: "Estoques",
      value: inventory.health,
      suffix: "%",
      decimals: 1,
      context: `Saúde por valor · ${dayLabel(inventory.date)}`,
      tone:
        inventory.health != null && inventory.health < 50
          ? "negative"
          : "warning",
      signalLabel:
        inventory.buckets.unknown / inventory.positive_value > 0.2
          ? "Dados parciais"
          : undefined,
      trend: {
        label: "Grupos com saldo · máximos diários",
        values: data.inventory.group_daily_max
          .slice(-30)
          .map((row) => row.groups),
      },
    },
    ...(owner
      ? [
          {
            id: "capital",
            label: "Capital de giro",
            value: finance.working_capital,
            prefix: "R$ ",
            decimals: 0,
            context: "Caixa + receber − pagar",
            trend: {
              label: "Agenda líquida prevista",
              values: finance.exposure.map(
                (row) => row.receivable - row.payable,
              ),
              estimated: true,
            },
            missingLabel: "Carteira parcial",
            signalLabel:
              finance.working_capital == null ? "Conciliar" : undefined,
            tone:
              finance.working_capital == null
                ? ("warning" as const)
                : finance.working_capital < 0
                  ? ("negative" as const)
                  : ("positive" as const),
          },
        ]
      : []),
    {
      id: "relationships",
      label: "Relacionamento",
      value: mtd.retention,
      suffix: "%",
      decimals: 1,
      context: `${integer(mtd.newCustomers)} novos · coorte do mês`,
      trend: {
        label: "Retenção ao longo do mês",
        values: mtd.daily.map((point) => point.retention),
      },
    },
  ];
  const customers = selected.customers.filter((row) =>
    row.name
      .toLocaleLowerCase("pt-BR")
      .includes(search.toLocaleLowerCase("pt-BR")),
  );
  const filters = (
    <FilterBar>
      <DateRangeFilter
        value={range}
        onChange={setRange}
        clock={clock}
        minDate="2024-11-27"
        futureDays={tab === "finance" ? 7 : 0}
      />
      <FilterSelect
        label="Loja"
        value="01"
        options={[{ value: "01", label: "Loja 01" }]}
      />
    </FilterBar>
  );
  const navigate = (next: string) => {
    setScreen(next);
    setSearch("");
  };
  return (
    <Workspace
      title={titles[screen]}
      breadcrumbs={[{ label: "Loja 01", onClick: () => navigate("dashboard") }]}
      context={
        <span className={styles.store}>
          <Store size={16} /> Loja 01
        </span>
      }
      navigation={destinations}
      active={screen}
      onNavigate={navigate}
      account={
        <>
          Referência local
          <br />
          Dados mascarados
        </>
      }
      actions={
        <>
          <div className={styles.role}>
            <FilterSelect
              label="Perfil de referência"
              value={role}
              options={[
                { value: "owner", label: "Proprietário" },
                { value: "manager", label: "Gerente" },
              ]}
              onValueChange={(value) => {
                setRole(value);
                setTab(value === "owner" ? "finance" : "sales");
              }}
            />
          </div>
          <ContextHelp
            label="Referência do sistema visual"
            summary="Origem, datas e critérios dos dados usados nesta referência."
          >
            <p>
              Ambiente local para revisar composições e estados. O seletor de
              perfil simula a navegação; permissões reais continuam no BFF.
            </p>
            <p>
              Dados agregados do Grafana mascarado, capturados em 18/11/2026.
              Períodos relativos usam essa data fixa. O banco tem histórico
              completo para reconstrução do saldo escriturado; o estoque tem
              snapshot por SKU em 19/11. Meta e saldo disponível confirmado pelo
              banco continuam separados.
            </p>
          </ContextHelp>
        </>
      }
    >
      {screen === "dashboard" && (
        <KpiTabs
          items={kpis}
          value={tab}
          onValueChange={setTab}
          filters={filters}
          mobileFilterLabel={dateRangeSummary(range, clock)}
        >
          {tab === "sales" && (
            <AnalysisGrid>
              <DataPanel
                title="Vendas acumuladas no dia"
                metric={money(pageIntraday.at(-1)?.values.value ?? 0)}
                detail={`${dayLabel(range.end)} · horário da loja`}
                help="Acumulado de vendas válidas. Receita operacional = valor líquido menos adiantamento de troca externa. O snapshot é estático; a tela de produto usará atualização ao vivo."
              >
                <LineChart
                  data={pageIntraday}
                  series={series}
                  label={`Vendas acumuladas em ${dayLabel(range.end)}`}
                  height={224}
                  formatValue={money}
                  formatTick={compact}
                  curve="linear"
                />
              </DataPanel>
              <DataPanel
                title="Vendas acumuladas no período"
                metric={money(selected.revenue)}
                help="Sem meta confirmada no fixture, este bloco permanece neutro. Não atribuir meta, cor de desempenho ou previsão artificial."
              >
                <LineChart
                  data={toPoints(selected.daily, true)}
                  series={series}
                  label="Vendas acumuladas no período"
                  height={224}
                  formatValue={money}
                  formatTick={compact}
                  curve="linear"
                />
              </DataPanel>
              <DataPanel
                title="Vendas no período"
                span="twoThirds"
                metric={money(selected.revenue)}
                detail={`${integer(selected.transactions)} vendas válidas`}
              >
                <LineChart
                  data={toPoints(selected.daily)}
                  series={series}
                  label="Vendas diárias no período"
                  height={214}
                  formatValue={money}
                  formatTick={compact}
                  curve="linear"
                />
              </DataPanel>
              <DataPanel
                title="Vendas por representante"
                span="third"
                help="Os seis maiores valores no período selecionado. Todos os nomes são mascarados."
              >
                <Breakdown
                  valueLabel="Vendas por representante"
                  rows={selected.sellers.slice(0, 6).map((row) => ({
                    label: row.label,
                    value: row.revenue,
                    formatted: money(row.revenue),
                  }))}
                />
              </DataPanel>
              <DataPanel
                title="Resultados por representante"
                span="full"
                action={
                  <Badge tone="neutral" size="sm">
                    {selected.sellers.length} representantes
                  </Badge>
                }
              >
                <SortableDataTable
                  rows={selected.sellers}
                  rowKey="label"
                  caption="Resultados no período"
                  minWidth={540}
                  columns={[
                    { key: "label", label: "Representante", sortable: true },
                    {
                      key: "transactions",
                      label: "Vendas",
                      sortable: true,
                      numeric: true,
                    },
                    {
                      key: "revenue",
                      label: "Receita operacional",
                      sortable: true,
                      numeric: true,
                      render: (_, row) => money(row.revenue),
                    },
                  ]}
                />
              </DataPanel>
            </AnalysisGrid>
          )}
          {tab === "relationships" && (
            <AnalysisGrid>
              <DataPanel
                title="Retorno da base conhecida"
                metric={
                  selected.retention == null
                    ? "Indisponível"
                    : percent(selected.retention)
                }
                detail={`${integer(selected.returned)} de ${integer(selected.cohort)} clientes`}
                help="A base é congelada no início do período: clientes identificados com compra válida anterior. O numerador conta os membros que voltaram a comprar no período. Novos clientes ficam fora dessa taxa; o cliente genérico DIVERSOS também."
              >
                <Breakdown
                  rows={[
                    {
                      label: "Voltaram no período",
                      value: selected.returned,
                      formatted: integer(selected.returned),
                    },
                    {
                      label: "Ainda não voltaram",
                      value: selected.cohort - selected.returned,
                      formatted: integer(selected.cohort - selected.returned),
                    },
                  ]}
                />
              </DataPanel>
              <DataPanel
                title="Novos clientes"
                metric={integer(selected.newCustomers)}
                detail="Primeira compra válida no período"
                help="Clientes identificados cuja primeira compra válida ocorreu entre o início e o fim do período. O histórico do fixture começa em dezembro de 2024; clientes anteriores podem parecer novos nessa fronteira."
              >
                <Breakdown
                  rows={[
                    {
                      label: "Novos",
                      value: selected.newCustomers,
                      formatted: integer(selected.newCustomers),
                    },
                    {
                      label: "Já conhecidos que voltaram",
                      value: selected.returned,
                      formatted: integer(selected.returned),
                    },
                  ]}
                />
              </DataPanel>
              <DataPanel
                title="Clientes para acompanhar"
                span="full"
                help="Até 40 maiores receitas identificadas no período. É uma referência visual da lista, sem disparos ou contatos automáticos."
              >
                {customerTable(customers)}
              </DataPanel>
            </AnalysisGrid>
          )}
          {(tab === "finance" || tab === "capital") && (
            <FinanceReference range={range} capital={tab === "capital"} />
          )}
          {tab === "inventory" && (
            <InventoryReference range={range} costs={owner} />
          )}
        </KpiTabs>
      )}
      {screen === "customers" && (
        <>
          <FilterBar>
            <SearchField
              label="Buscar cliente"
              labelHidden
              placeholder="Buscar cliente"
              value={search}
              onValueChange={setSearch}
            />
            <DateRangeFilter
              value={range}
              onChange={setRange}
              clock={data.clock}
              minDate="2024-11-27"
            />
          </FilterBar>
          <AnalysisGrid>
            <DataPanel
              title="Relacionamento com clientes"
              span="full"
              action={
                <Badge tone="neutral" size="sm">
                  {customers.length} clientes
                </Badge>
              }
            >
              {customerTable(customers)}
            </DataPanel>
          </AnalysisGrid>
        </>
      )}
      {screen === "queue" && (
        <>
          <FilterBar>
            <FilterSelect
              label="Loja"
              value="01"
              options={[{ value: "01", label: "Loja 01" }]}
            />
          </FilterBar>
          <AnalysisGrid>
            <DataPanel title="Fila de atendimento" span="full">
              <EmptyState
                title="Nenhum atendimento nesta referência"
                description="Os dados do Grafana não incluem turnos ou atendimentos da lista da vez."
                icon={<Clock3 size={20} />}
              />
            </DataPanel>
          </AnalysisGrid>
        </>
      )}
      {screen === "system" && <SystemLibrary />}
    </Workspace>
  );
}

function customerTable(rows: typeof mtd.customers) {
  return (
    <SortableDataTable
      rows={rows}
      rowKey="name"
      minWidth={640}
      caption="Clientes identificados · nomes mascarados"
      emptyMessage="Nenhum cliente encontrado"
      columns={[
        { key: "name", label: "Cliente", sortable: true },
        { key: "cohort", label: "Primeira compra", sortable: true },
        {
          key: "lastPurchase",
          label: "Última compra",
          sortable: true,
          render: (_, row) => dayLabel(row.lastPurchase),
        },
        {
          key: "visits",
          label: "Compras no período",
          numeric: true,
          sortable: true,
        },
        {
          key: "revenue",
          label: "Receita no período",
          numeric: true,
          sortable: true,
          render: (_, row) => money(row.revenue),
        },
      ]}
    />
  );
}

function SystemLibrary() {
  const [state, setState] = useState("ready");
  const [savedName, setSavedName] = useState("Resumo diário");
  const [draftName, setDraftName] = useState(savedName);
  const [saved, setSaved] = useState(false);
  return (
    <>
      <FilterBar>
        <FilterSelect
          label="Estado de referência"
          value={state}
          onValueChange={setState}
          options={[
            { value: "ready", label: "Com dados" },
            { value: "loading", label: "Carregando" },
            { value: "empty", label: "Sem resultados" },
            { value: "error", label: "Erro recuperável" },
          ]}
        />
      </FilterBar>
      <AnalysisGrid>
        <DataPanel title="Superfícies e hierarquia" span="twoThirds">
          <div className={styles.swatches}>
            {[
              ["Frame", "var(--fq-frame)"],
              ["Workspace", "var(--surface)"],
              ["Superfície de apoio", "var(--surface-muted)"],
              ["Seleção", "var(--fq-navigation-selected)"],
            ].map(([label, color]) => (
              <div key={label}>
                <span style={{ background: color }} />
                {label}
              </div>
            ))}
          </div>
          <div className={styles.typeSamples}>
            <strong>Informação que merece atenção.</strong>
            <span>
              Inter · 14 px para conteúdo, 13 px para metadados, números
              tabulares.
            </span>
            <span className={styles.largeNumber}>R$ 94.670,84</span>
          </div>
        </DataPanel>
        <DataPanel title="Significado das cores" span="third">
          <div className={styles.statusList}>
            <StatusValue tone="positive">
              + R$ 3.240 · saldo positivo
            </StatusValue>
            <StatusValue tone="warning">Abaixo da meta · atenção</StatusValue>
            <StatusValue tone="negative">
              − R$ 1.280 · saldo negativo
            </StatusValue>
            <StatusValue tone="neutral">
              Indisponível · evidência ausente
            </StatusValue>
            <small>Exemplos visuais; não são indicadores da loja.</small>
          </div>
        </DataPanel>
        <DataPanel
          title="Estado de um bloco"
          span="twoThirds"
          help="Preserve o título e o espaço do bloco durante o carregamento. Erros oferecem recuperação; vazio não é zero; indisponível identifica evidência ausente."
        >
          {state === "ready" && (
            <MetricCard
              label="Receita operacional · fixture"
              value={mtd.revenue}
              prefix="R$ "
              decimals={2}
              locale="pt-BR"
              context="1 — 18 de novembro de 2026"
            />
          )}
          {state === "loading" && (
            <div
              role="status"
              aria-label="Carregando indicadores"
              className={styles.loading}
            >
              <Skeleton />
              <Skeleton />
              <Skeleton />
            </div>
          )}
          {state === "empty" && (
            <EmptyState
              title="Nenhum resultado"
              description="Ajuste os filtros para ampliar a consulta."
            />
          )}
          {state === "error" && (
            <div role="alert">
              <EmptyState
                title="Não foi possível carregar"
                description="Seus filtros foram preservados."
                action={
                  <Button variant="secondary" onClick={() => setState("ready")}>
                    Tentar novamente
                  </Button>
                }
              />
            </div>
          )}
        </DataPanel>
        <DataPanel title="Ações e ajuda" span="third">
          <form
            className={styles.exampleForm}
            onSubmit={(event) => {
              event.preventDefault();
              setSavedName(draftName.trim());
              setDraftName(draftName.trim());
              setSaved(true);
            }}
          >
            <Input
              label="Nome da visão · exemplo"
              value={draftName}
              required
              onChange={(event) => {
                setDraftName(event.target.value);
                setSaved(false);
              }}
            />
            <div className={styles.actionsSample}>
              <Button
                type="submit"
                disabled={!draftName.trim() || draftName.trim() === savedName}
              >
                Salvar
              </Button>
              <Button
                type="button"
                variant="secondary"
                disabled={draftName === savedName}
                onClick={() => {
                  setDraftName(savedName);
                  setSaved(false);
                }}
              >
                Cancelar
              </Button>
              <ContextHelp label="Ajuda contextual">
                A explicação fica junto da decisão, acessível por teclado e
                toque. Este formulário altera somente o exemplo local.
              </ContextHelp>
            </div>
            <span className={styles.formStatus} role="status">
              {saved ? "Salvo neste exemplo." : ""}
            </span>
          </form>
        </DataPanel>
        <DataPanel title="Catálogo de integrações" span="full">
          <div className={styles.recipes}>
            <IntegrationGroup title="ERPs">
              <Card
                title="Varejonline"
                titlePrefix={<IntegrationLogo src="/integration-logos/varejonline.png" />}
                description="Produtos, estoque, vendas e financeiro."
                meta={<Badge tone="success">Conectado</Badge>}
              />
            </IntegrationGroup>
            <IntegrationGroup title="Bancos">
              <Card
                title="Banco Inter"
                titlePrefix={<IntegrationLogo src="/integration-logos/inter.svg" />}
                description="Consulta diária de saldo da conta PJ."
                meta={<Badge tone="neutral">Nenhuma conta vinculada</Badge>}
              />
            </IntegrationGroup>
          </div>
        </DataPanel>
        <DataPanel title="Receitas de tela" span="full">
          <div className={styles.recipes}>
            <div>
              <BarChart3 size={18} />
              <strong>Análise</strong>
              <span>
                Workspace → KPI tabs → uma linha de filtros → gráfico principal
                → detalhes.
              </span>
            </div>
            <div>
              <Users size={18} />
              <strong>Operação</strong>
              <span>
                Workspace → busca e filtros → lista → detalhe contextual.
              </span>
            </div>
            <div>
              <BookOpen size={18} />
              <strong>Configuração</strong>
              <span>
                Workspace → seções por tarefa → campos → ações locais e estado
                de salvamento.
              </span>
            </div>
          </div>
        </DataPanel>
      </AnalysisGrid>
    </>
  );
}
