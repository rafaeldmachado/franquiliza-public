"use client";

import { MetricCard } from "@/components/arc/metric-card/metric-card";
import { ChartPanel } from "./bi-visuals";
import { SortableDataTable } from "@/components/arc/sortable-data-table/sortable-data-table";
import { Button } from "@/components/arc/button/button";
import { AnalysisGrid, DataPanel } from "@/components/system/blocks";
import type { BiMetric, BiChart, BiTable, BiFormat } from "./bi-types";
import type { ReactNode } from "react";
import s from "./workspace.module.css";

import { numeric, biNumber, biValue } from "./bi-format";
export { biNumber, biValue } from "./bi-format";

export function BiMetrics({
  items,
  currency,
  className,
}: {
  items: BiMetric[];
  currency: string;
  className?: string;
}) {
  return (
    <div className={className || s.metrics}>
      {items.map((item) => {
        const value = biNumber(item.value),
          change = biNumber(item.change);
        return (
          <MetricCard
            key={item.id}
            label={item.label}
            compact={Boolean(className)}
            value={
              value === null
                ? null
                : item.format === "percent"
                  ? value * 100
                  : value
            }
            prefix={
              item.format === "money"
                ? currency === "BRL"
                  ? "R$\u00a0"
                  : currency + " "
                : undefined
            }
            suffix={item.format === "percent" ? "%" : undefined}
            decimals={
              item.format === "integer" ? 0 : item.format === "percent" ? 1 : 2
            }
            locale="pt-BR"
            context={item.context || "No escopo e período selecionados."}
            change={
              change === null
                ? undefined
                : `${change > 0 ? "+" : ""}${new Intl.NumberFormat("pt-BR", { style: "percent", maximumFractionDigits: 1 }).format(change)} vs. período anterior`
            }
          />
        );
      })}
    </div>
  );
}

export function BiCharts({
  items,
  currency,
  metrics,
  singleColumn,
}: {
  items: BiChart[];
  currency: string;
  metrics?: BiMetric[];
  singleColumn?: boolean;
}) {
  if (!items.length) return null;
  return (
    <AnalysisGrid inset={false}>
      {items.map((item) => (
        <ChartPanel
          key={item.id}
          item={item}
          currency={currency}
          span={singleColumn ? "full" : "half"}
          metric={
            item.projected && metrics
              ? biValue(
                  metrics.find((m) => m.id === "cash-lowest")?.value,
                  "money",
                  currency,
                )
              : undefined
          }
          detail={
            item.projected &&
            metrics && (
              <>
                Menor saldo sem novas vendas
                <br />
                Com novas vendas ·{" "}
                {biValue(
                  metrics.find((m) => m.id === "cash-lowest-with-sales")?.value,
                  "money",
                  currency,
                )}
              </>
            )
          }
        />
      ))}
    </AnalysisGrid>
  );
}

export function BiTables({
  items,
  currency,
  offset,
  loading,
  onPage,
  start,
  end,
  timezone,
  rowAction,
}: {
  items: BiTable[];
  currency: string;
  offset: number;
  loading: boolean;
  onPage: (offset: number) => void;
  start: string;
  end: string;
  timezone?: string;
  rowAction?: (row: Record<string, unknown>) => ReactNode;
}) {
  return (
    <>
      {items.map((item) => (
        <DataPanel
          key={item.id}
          title={item.title}
          help={item.description}
          span="full"
        >
          <div className={s.table}>
            <SortableDataTable
              caption={item.title}
              minWidth={Math.max(
                560,
                item.columns.reduce(
                  (sum, col) =>
                    sum +
                    (col.key === "customer" || col.key === "customer_name"
                      ? 240
                      : col.format === "datetime"
                        ? 180
                        : col.format === "money"
                          ? 150
                          : 165),
                  0,
                ),
              )}
              rowKey={(row) => String(row.id || row.label)}
              rows={item.rows.map((row, index) =>
                Object.fromEntries([
                  ...Object.entries(row).map(([key, value]) => [
                    key,
                    numeric.has(
                      item.columns.find((column) => column.key === key)
                        ?.format || "text",
                    )
                      ? biNumber(value)
                      : value,
                  ]),
                  ["id", row.id || `${item.id}:${offset + index}`],
                ]),
              )}
              columns={[
                ...item.columns.map((column) => ({
                  key: column.key,
                  label: column.label,
                  numeric: numeric.has(column.format),
                  render: (value: unknown, row: Record<string, unknown>) =>
                    column.key === "customer" && rowAction ? (
                      rowAction(row)
                    ) : column.key === "store_name" &&
                      typeof row.store_id === "string" ? (
                      <a
                        className={s.externalLink}
                        href={`/gestao/overview?${new URLSearchParams({ store_id: row.store_id, start, end })}`}
                      >
                        {String(value)}
                      </a>
                    ) : (
                      biValue(value, column.format, currency, timezone)
                    ),
                })),
                ...(rowAction &&
                !item.columns.some((col) => col.key === "customer")
                  ? [
                      {
                        key: "_action",
                        label: "Ações",
                        render: (_: unknown, row: Record<string, unknown>) =>
                          rowAction(row),
                      },
                    ]
                  : []),
              ]}
              emptyMessage="Nenhum registro no escopo selecionado."
            />
          </div>
          <div className={s.actions}>
            {(item.next_offset !== null ||
              (offset > 0 && item === items[0])) && (
              <>
                <Button
                  variant="secondary"
                  disabled={loading || offset === 0}
                  onClick={() => onPage(Math.max(0, offset - 50))}
                >
                  Página anterior
                </Button>
                <span>
                  {offset + 1}–{offset + item.rows.length}
                </span>
                <Button
                  variant="secondary"
                  disabled={loading || item.next_offset === null}
                  onClick={() => onPage(item.next_offset!)}
                >
                  Próxima página
                </Button>
              </>
            )}
          </div>
        </DataPanel>
      ))}
    </>
  );
}
