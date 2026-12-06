"use client";

import { useState } from "react";
import {
  ResponsiveContainer,
  ComposedChart,
  Line,
  Bar,
  CartesianGrid,
  XAxis,
  YAxis,
  Tooltip,
} from "recharts";
import { SortableDataTable } from "@/components/arc/sortable-data-table/sortable-data-table";
import { Button } from "@/components/arc/button/button";
import SegmentedControl from "@/components/arc/segmented-control/segmented-control";
import { Gauge } from "@/components/arc/gauge/gauge";
import { CalendarClock, ChartNoAxesCombined } from "lucide-react";
import { DataPanel } from "@/components/system/blocks";
import { NothingHere } from "./ui";
import { biNumber, biValue } from "./bi-format";
import type { BiChart, BiGauge } from "./bi-types";
import s from "./retail-bi.module.css";

const colors = [
  "var(--fq-chart-primary)",
  "var(--fq-chart-secondary)",
  "var(--fq-chart-tertiary)",
  "var(--fq-chart-comparison)",
  "var(--fq-chart-5)",
  "var(--fq-chart-6)",
  "var(--fq-chart-7)",
  "var(--fq-chart-8)",
];
function axisLabel(value: string, kind?: string) {
  if (kind === "month" && /^\d{4}-\d{2}/.test(value))
    return `${value.slice(5, 7)}/${value.slice(2, 4)}`;
  if (kind === "hour") {
    const hour = Number(value);
    return `${Math.floor(hour)}:${String(Math.round((hour % 1) * 60)).padStart(2, "0")}`;
  }
  return /^\d{4}-\d{2}-\d{2}/.test(value)
    ? value.slice(5, 10).split("-").reverse().join("/")
    : value;
}
export function ChartPanel({
  item,
  currency,
  compact = false,
  span = "half",
  metric,
  detail,
}: {
  item: BiChart;
  currency: string;
  compact?: boolean;
  span?: "third" | "half" | "full";
  metric?: React.ReactNode;
  detail?: React.ReactNode;
}) {
  const [table, setTable] = useState(false),
    [measure, setMeasure] = useState("primary");
  const histogram = item.kind === "histogram";
  const alternate = measure === "alternate" ? item.alternate : undefined;
  const series = alternate?.series ?? item.series;
  const points = item.points.map((p) => ({
    label: p.label,
    ...Object.fromEntries(
      Object.entries(p.values).map(([k, v]) => [k, biNumber(v)]),
    ),
  }));
  const format = alternate?.format ?? (histogram && alternate ? "money" : item.format);
  const hasData = points.some((p) =>
    series.some((field) => biNumber(p[field.key as keyof typeof p]) !== null),
  );
  return (
    <DataPanel
      title={item.title}
      help={item.description || undefined}
      span={span}
      metric={metric}
      detail={detail}
      action={
        hasData && (
          <Button
            variant="ghost"
            size="sm"
            onClick={() => setTable(!table)}
            aria-pressed={table}
          >
            {table ? "Gráfico" : "Dados"}
          </Button>
        )
      }
    >
      {item.alternate && (
        <div className={s.chartControl}>
          <SegmentedControl
            label={histogram ? "Medida do histograma" : item.title}
            value={measure}
            onValueChange={setMeasure}
            options={[
              { value: "primary", label: item.series[0].label },
              { value: "alternate", label: item.alternate.series[0].label },
            ]}
          />
        </div>
      )}
      {!hasData ? (
        <NothingHere
          icon={item.projected ? <CalendarClock /> : <ChartNoAxesCombined />}
          title={
            item.projected
              ? "Projeção indisponível"
              : "Sem observações neste período"
          }
          description={
            item.empty_reason ||
            (item.projected
              ? "Selecione dias dentro do horizonte da projeção."
              : "")
          }
        />
      ) : table ? (
        <div className={s.chartData}>
          <SortableDataTable
            caption={item.title}
            rowKey="key"
            rows={item.points.map((point) => ({
              key: point.key,
              label: axisLabel(point.label, item.x_format),
              ...Object.fromEntries(
                Object.entries(point.values).map(([key, value]) => [
                  key,
                  biNumber(value),
                ]),
              ),
            }))}
            columns={[
              { key: "label", label: "Período" },
              ...series.map((field, index) => ({
                key: field.key,
                label: field.label,
                numeric: true,
                render: (value: unknown) =>
                  biValue(
                    value,
                    histogram && index > 0 ? "percent" : format,
                    currency,
                  ),
              })),
            ]}
          />
        </div>
      ) : (
        <div
          className={s.chart}
          data-compact={compact}
          role="img"
          aria-label={`${item.title}. ${points.length} observações. Use Dados para consultar os valores.`}
        >
          <ResponsiveContainer width="100%" height="100%" minWidth={0}>
            <ComposedChart
              data={points}
              margin={{
                top: 12,
                right: histogram ? 8 : 12,
                bottom: 0,
                left: 0,
              }}
              accessibilityLayer
            >
              <CartesianGrid
                vertical={false}
                stroke="var(--border)"
                strokeDasharray="3 4"
              />
              <XAxis
                dataKey="label"
                tickFormatter={(v) => axisLabel(String(v), item.x_format)}
                tickLine={false}
                axisLine={false}
                minTickGap={24}
                tick={{ fill: "var(--text-muted)", fontSize: 11 }}
                dy={8}
              />
              <YAxis
                yAxisId="value"
                tickLine={false}
                axisLine={false}
                width={52}
                tick={{ fill: "var(--text-muted)", fontSize: 11 }}
                tickFormatter={(v) =>
                  format === "percent"
                    ? biValue(v, "percent", currency)
                    : new Intl.NumberFormat("pt-BR", {
                        notation: "compact",
                        maximumFractionDigits: 1,
                      }).format(v)
                }
              />
              {histogram && (
                <YAxis
                  yAxisId="cumulative"
                  orientation="right"
                  domain={[0, 1]}
                  tickFormatter={(v) => `${Math.round(v * 100)}%`}
                  tickLine={false}
                  axisLine={false}
                  width={42}
                  tick={{ fill: "var(--text-muted)", fontSize: 11 }}
                />
              )}
              <Tooltip
                labelFormatter={(value) =>
                  axisLabel(String(value), item.x_format)
                }
                formatter={(value, name, entry) => [
                  biValue(
                    value,
                    histogram && String(entry.dataKey).startsWith("cumulative_")
                      ? "percent"
                      : format,
                    currency,
                  ),
                  name,
                ]}
                contentStyle={{
                  background: "var(--surface)",
                  borderColor: "var(--border)",
                  borderRadius: 8,
                  fontSize: 12,
                  color: "var(--foreground)",
                }}
              />
              {series.map((field, index) =>
                item.kind === "stacked-bar" ||
                item.kind === "grouped-bar" ||
                (histogram && index === 0) ? (
                  <Bar
                    key={field.key}
                    dataKey={field.key}
                    name={field.label}
                    yAxisId="value"
                    stackId={item.kind === "stacked-bar" ? "total" : undefined}
                    fill={colors[index % colors.length]}
                    maxBarSize={28}
                    isAnimationActive={false}
                  />
                ) : (
                  <Line
                    key={field.key}
                    dataKey={field.key}
                    name={field.label}
                    yAxisId={histogram ? "cumulative" : "value"}
                    type="linear"
                    stroke={colors[index % colors.length]}
                    strokeWidth={index === 0 ? 2.5 : 1.6}
                    strokeDasharray={
                      index > 0
                        ? "2 4"
                        : item.projected ||
                            field.key === "forecast" ||
                            item.id === "forecast"
                          ? "5 4"
                          : undefined
                    }
                    dot={false}
                    activeDot={{ r: 4 }}
                    connectNulls={field.connect_nulls === true}
                    isAnimationActive={false}
                  />
                ),
              )}
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      )}
      {hasData && (
        <div className={s.legend}>
          {series.map((field, index) => (
            <span key={field.key}>
              <i style={{ background: colors[index % colors.length] }} />
              {field.label}
            </span>
          ))}
        </div>
      )}
    </DataPanel>
  );
}
export function GaugePanel({
  item,
  currency,
}: {
  item: BiGauge;
  currency: string;
}) {
  const value = biNumber(item.value),
    reference = biNumber(item.reference);
  const ratio =
    value !== null && reference !== null && reference > 0
      ? (value / reference) * 100
      : null;
  return (
    <DataPanel title={item.title} span="third" help={item.context}>
      <div className={s.gauge}>
        <strong className={s.gaugeAmount}>
          {biValue(value, item.format, currency)}
        </strong>
        {ratio === null ? (
          <p className={s.muted}>Referência comparável indisponível</p>
        ) : (
          <Gauge
            value={ratio}
            max={Math.max(130, ratio)}
            label="da referência"
            formatValue={(n) => `${Math.round(n)}%`}
            thresholds={[
              { from: 0, tone: "warning", label: "Abaixo da referência" },
              { from: 100, tone: "success", label: "Referência alcançada" },
            ]}
          />
        )}
        <div className={s.gaugeReference}>
          <span>{item.context}</span>
          <strong>{biValue(item.reference, item.format, currency)}</strong>
        </div>
        {item.benchmark != null && (
          <div className={s.gaugeReference}>
            <span>Média comparável</span>
            <strong>{biValue(item.benchmark, item.format, currency)}</strong>
          </div>
        )}
      </div>
    </DataPanel>
  );
}
