"use client";

import { AnalysisGrid, Breakdown, DataPanel } from "@/components/system/blocks";
import {
  hasTrend,
  type KpiTab,
  type KpiTrend,
} from "@/components/system/kpi-tabs";
import { CalendarDays, PackageSearch, Users } from "lucide-react";
import { Progress } from "@/components/arc/progress/progress";
import { NothingHere } from "./ui";
import { biNumber, biValue } from "./bi-format";
import type { BiMetric, BiReport, BiTopic } from "./bi-types";
import s from "./retail-bi.module.css";

const primary = ["cash", "sales", "inventory", "working-capital", "customers"];

export function dashboardTabs(topics: BiTopic[], data?: BiReport): KpiTab[] {
  const allowed = new Map(topics.map((topic) => [topic.id, topic]));
  const metric = (id: string) => data?.metrics.find((item) => item.id === id);
  const value = (id: string) => biNumber(metric(id)?.value);
  const currency = data?.meta.currency || "BRL";
  const amount = (id: string) => biValue(value(id), "money", currency);
  const end = data?.meta.end.slice(5).split("-").reverse().join("/");
  const month = end ? `Mês até ${end}` : "Mês atual";
  function trend(
    id: string,
    key = "value",
    estimated = false,
  ): KpiTrend | null | undefined {
    if (!data) return undefined;
    const chart = data.charts.find((item) => item.id === id);
    const values =
      chart?.points.map((point) => biNumber(point.values[key])) ?? [];
    return chart && hasTrend(values)
      ? { label: chart.title, values, estimated }
      : null;
  }
  function signed(value: number | null) {
    return value === null || value === 0
      ? undefined
      : value < 0
        ? "negative"
        : "positive";
  }
  const stock = metric("stock-health");
  const stockRatio = value("stock-health");
  const position = value("working-capital");
  const cash = value("cash-lowest");
  const retention = value("customer-retention");
  const sales = metric("sales-mtd");
  const money = {
    prefix: currency === "BRL" ? "R$\u00a0" : `${currency}\u00a0`,
    decimals: 2,
  };
  const cards: KpiTab[] = [
    {
      id: "cash",
      label: "Financeiro",
      value: cash,
      ...money,
      context:
        value("cash-lowest-with-sales") === null
          ? "Sem novas vendas · próximos 7 dias"
          : `${amount("cash-lowest-with-sales")} com vendas · 7 dias`,
      tone: signed(cash),
      signalLabel: cash !== null && cash < 0 ? "Negativo" : "Positivo",
      trend:
        trend("cash-projection", "without_sales", true) ??
        trend("cash-activity"),
    },
    {
      id: "sales",
      label: "Vendas",
      value: value("sales-mtd"),
      ...money,
      context:
        value("sales-today") === null
          ? month
          : `${amount("sales-today")} hoje · ${month.toLowerCase()}`,
      tone: sales?.tone,
      signalLabel: sales?.signal,
      trend: trend("sales-daily"),
    },
    {
      id: "inventory",
      label: "Estoques",
      value: stockRatio === null ? null : stockRatio * 100,
      suffix: "%",
      decimals: 1,
      context: stock?.observed_at
        ? `Saúde por valor · ${biValue(stock.observed_at, "date", currency)}`
        : "Saúde por valor",
      trend: trend("inventory-groups"),
    },
    {
      id: "working-capital",
      label: "Capital de giro",
      value: position,
      ...money,
      context: "Caixa + receber − pagar",
      missingLabel: data ? "Carteira parcial" : undefined,
      trend: trend("capital-trajectory", "position", true),
      tone: position === null && data ? "warning" : signed(position),
      signalLabel:
        position === null
          ? "Conciliar"
          : position < 0
            ? "Negativo"
            : "Positivo",
    },
    {
      id: "customers",
      label: "Relacionamento",
      value: retention === null ? null : retention * 100,
      suffix: "%",
      decimals: 1,
      context:
        value("customer-new") === null
          ? "Retenção da base conhecida"
          : `${biValue(value("customer-new"), "integer", currency)} novos · coorte do mês`,
      trend: trend("cohort-retention"),
    },
  ];
  const scoped = cards.filter((card) => allowed.has(card.id));
  if (scoped.length) return scoped;
  return topics
    .filter(({ id }) => id !== "overview")
    .map(({ id, label }) => ({
      id,
      label,
      value: null,
      context: "",
      missingLabel: "Ver análise",
    }));
}

const related: Record<string, string[]> = {
  sellers: ["sales"],
  forecast: ["sales", "inventory"],
  purchases: ["inventory"],
  receivables: ["cash", "working-capital"],
  payables: ["cash", "working-capital"],
  marketing: ["customers"],
};

export function dashboardTab(topic: string, cards: KpiTab[], fallback: string) {
  return (
    cards.find(({ id }) => id === topic)?.id ??
    related[topic]?.find((id) => cards.some((card) => card.id === id)) ??
    fallback
  );
}

export function defaultDashboardTopic(topics: BiTopic[]) {
  return (
    primary.find((id) => topics.some((topic) => topic.id === id)) ??
    topics.find((topic) => topic.id !== "overview")?.id ??
    "overview"
  );
}

const bucketLabels: Record<string, string> = {
  healthy: "Saudável",
  old: "Antigo",
  slow: "Sem giro",
  excess: "Excesso",
  unknown: "Sem classificação",
};

export function DashboardMeasure({ data }: { data: BiReport }) {
  const { topic, currency, start, end } = data.meta;
  const range = `${biValue(start, "date", currency)} – ${biValue(end, "date", currency)}`;
  const formatted = (item: BiMetric | undefined) =>
    item ? biValue(item.value, item.format, currency) : "Indisponível";
  if (topic === "inventory" && data.stock_health) {
    const { buckets, observed } = data.stock_health;
    const health = data.metrics.find((item) => item.id === "stock-health");
    const rows = Object.entries(bucketLabels)
      .filter(([id]) => id in buckets)
      .map(([id, label]) => ({
        label,
        value: Number(buckets[id]) * 100,
        formatted: biValue(buckets[id], "percent", currency),
      }));
    return (
      <AnalysisGrid inset={false}>
        <DataPanel
          span="full"
          title="Saúde do estoque por valor"
          metric={formatted(health)}
          detail={observed ? biValue(observed, "date", currency) : undefined}
          help={health?.context}
        >
          {rows.length ? (
            <Breakdown
              rows={rows}
              valueLabel="Participação no valor do estoque"
            />
          ) : (
            <NothingHere
              icon={<PackageSearch />}
              title="Sem posição de estoque para avaliar"
            />
          )}
        </DataPanel>
      </AnalysisGrid>
    );
  }
  if (topic === "customers" && data.known_cohort) {
    const cohort = data.known_cohort;
    return (
      <AnalysisGrid inset={false}>
        <DataPanel
          span="half"
          title="Retenção da base conhecida"
          metric={biValue(cohort.retention, "percent", currency)}
          detail={range}
          help="Clientes identificados com compra válida antes do início do período. Conta quantos voltaram no intervalo selecionado."
        >
          {cohort.known > 0 ? (
            <Progress
              value={cohort.returned}
              max={cohort.known}
              label={`${cohort.returned.toLocaleString("pt-BR")} de ${cohort.known.toLocaleString("pt-BR")} clientes voltaram`}
            />
          ) : (
            <NothingHere
              icon={<Users />}
              title="Sem clientes com compra anterior"
            />
          )}
        </DataPanel>
        <DataPanel
          span="half"
          title="Novos clientes"
          metric={biValue(cohort.new, "integer", currency)}
          detail={range}
          help="Primeira compra identificada no histórico importado."
        >
          {cohort.new === 0 && (
            <NothingHere
              icon={<Users />}
              title="Nenhuma primeira compra no período"
            />
          )}
        </DataPanel>
      </AnalysisGrid>
    );
  }
  if (topic === "working-capital") {
    const components = ["bank-balance", "ar", "ap"].map((id) =>
      data.metrics.find((item) => item.id === id),
    );
    const position = data.metrics.find((item) => item.id === "working-capital");
    return (
      <AnalysisGrid inset={false}>
        <DataPanel
          span="full"
          title="Caixa + receber − pagar"
          metric={formatted(position)}
          detail="Posição atual da loja"
          help={position?.context}
        >
          <dl className={s.positionComponents}>
            {components.map(
              (item) =>
                item && (
                  <div key={item.id}>
                    <dt>{item.label}</dt>
                    <dd>{formatted(item)}</dd>
                  </div>
                ),
            )}
          </dl>
        </DataPanel>
      </AnalysisGrid>
    );
  }
  if (
    topic === "cash" &&
    !data.charts.some((item) => item.id === "cash-projection")
  ) {
    return (
      <AnalysisGrid inset={false}>
        <DataPanel span="full" title="Saldo de caixa projetado">
          <NothingHere
            icon={<CalendarDays />}
            title="Escolha um período nos próximos sete dias"
          />
        </DataPanel>
      </AnalysisGrid>
    );
  }
  return null;
}
