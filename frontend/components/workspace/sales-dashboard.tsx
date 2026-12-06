"use client";

import { useState, type ReactNode } from "react";
import {
  AnalysisGrid,
  FilterBar,
  FilterSelect,
} from "@/components/system/blocks";
import {
  Tabs,
  TabsList,
  TabsTrigger,
  TabsContent,
} from "@/components/arc/tabs/tabs";
import { BiMetrics, BiTables, biValue } from "./bi-panels";
import { ChartPanel, GaugePanel } from "./bi-visuals";
import type { BiReport } from "./bi-types";
import s from "./retail-bi.module.css";

export function SalesDashboard({
  data,
  offset,
  loading,
  onPage,
  searchControls,
  facet,
  onFacet,
}: {
  data: BiReport;
  offset: number;
  loading: boolean;
  onPage: (offset: number) => void;
  searchControls?: ReactNode;
  facet: string;
  onFacet: (value: string) => void;
}) {
  const [detail, setDetail] = useState(
    data.tables.some((table) => table.id === "assortment")
      ? "assortment"
      : "day-sales",
  );
  const currency = data.meta.currency;
  const chart = (id: string, span: "half" | "full" = "half") => {
    const item = data.charts.find((c) => c.id === id);
    const headline = data.gauges?.find((gauge) =>
      id === "intraday"
        ? gauge.id === id
        : id === "month-forecast" && gauge.id === "monthly-comparison",
    );
    return item ? (
      <ChartPanel
        item={item}
        currency={currency}
        span={span}
        metric={headline && biValue(headline.value, "money", currency)}
        detail={
          headline &&
          (id === "intraday" ? "Realizado no dia" : "Realizado no mês")
        }
      />
    ) : null;
  };
  const gauge = (id: string) => {
    const item = data.gauges?.find((g) => g.id === id);
    return item ? <GaugePanel item={item} currency={currency} /> : null;
  };
  const principal = [
    "revenue",
    "transactions",
    "ticket",
    "average-price",
    "units-per-sale",
    "registration",
  ];
  return (
    <div className={s.workspace}>
      <AnalysisGrid inset={false}>
        {chart("intraday")}
        {chart("month-forecast")}
      </AnalysisGrid>
      <BiMetrics
        items={data.metrics
          .filter((m) => principal.includes(m.id))
          .map((m) => ({
            ...m,
            label:
              (
                {
                  revenue: "Vendas líquidas",
                  "units-per-sale": "PA · unidades por venda",
                  registration: "Clientes identificados",
                } as Record<string, string>
              )[m.id] || m.label,
          }))}
        currency={currency}
        className={s.metrics}
      />
      <div className={s.secondary}>
        {data.metrics
          .filter((m) => !principal.includes(m.id))
          .map((m) => (
            <span key={m.id}>
              {m.label}
              <strong>{biValue(m.value, m.format, currency)}</strong>
            </span>
          ))}
      </div>
      <AnalysisGrid inset={false}>
        {gauge("intraday")}
        {gauge("monthly-forecast")}
        {gauge("monthly-comparison")}
      </AnalysisGrid>
      <AnalysisGrid inset={false}>
        {chart("gross-daily")}
        {chart("gross-monthly")}
        {chart("seller-sales")}
        {chart("receivable-terms")}
      </AnalysisGrid>
      <AnalysisGrid inset={false}>
        {chart("average-price")}
        {chart("average-pa")}
        {chart("average-ticket")}
        {chart("weekly-attendances")}
      </AnalysisGrid>
      {chart("basket-histogram", "full")}
      {data.charts.some((c) => c.id.startsWith("assortment")) && (
        <AnalysisGrid inset={false}>
          {chart("assortment-season")}
          {chart("assortment-year")}
        </AnalysisGrid>
      )}
      <FilterBar label="Filtros dos detalhes">
        {searchControls}
        {Boolean(data.dimensions?.length) && (
          <FilterSelect
            label="Agrupar sortimento por"
            value={facet || "all"}
            onValueChange={(value) => onFacet(value === "all" ? "" : value)}
            options={[
              { value: "all", label: "Sem agrupamento adicional" },
              ...(data.dimensions || []).map((dimension) => ({
                value: dimension.id,
                label: dimension.label,
              })),
            ]}
          />
        )}
      </FilterBar>
      <Tabs
        value={detail}
        onValueChange={(value) => {
          setDetail(value);
          onPage(0);
        }}
      >
        <TabsList aria-label="Detalhes das vendas">
          {data.tables.map((table) => (
            <TabsTrigger key={table.id} value={table.id}>
              {table.title}
            </TabsTrigger>
          ))}
        </TabsList>
        {data.tables.map((table) => (
          <TabsContent key={table.id} value={table.id}>
            <BiTables
              items={[table]}
              currency={currency}
              offset={offset}
              loading={loading}
              onPage={onPage}
              start={data.meta.start}
              end={data.meta.end}
              timezone={data.meta.timezone}
            />
          </TabsContent>
        ))}
      </Tabs>
    </div>
  );
}
