"use client";

import {
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { ArrowLeft, ChevronRight, SlidersHorizontal } from "lucide-react";
import { Button } from "@/components/arc/button/button";
import {
  Drawer,
  DrawerContent,
  DrawerTrigger,
} from "@/components/arc/drawer/drawer";
import { useMobileLayout } from "./use-mobile-layout";
import { Area, AreaChart, ResponsiveContainer, YAxis } from "recharts";
import {
  MetricCard,
  type MetricCardProps,
} from "@/components/arc/metric-card/metric-card";
import {
  Tabs,
  TabsList,
  TabsTrigger,
  TabsContent,
} from "@/components/arc/tabs/tabs";
import { KpiSignal, type MetricTone } from "./blocks";
import styles from "./blocks.module.css";

export interface KpiTab extends Pick<
  MetricCardProps,
  | "label"
  | "value"
  | "context"
  | "prefix"
  | "suffix"
  | "decimals"
  | "missingLabel"
> {
  id: string;
  /** Only assign business status after a defined comparison. Direction alone is not sentiment. */
  tone?: MetricTone;
  signalLabel?: string;
  trend?: KpiTrend | null;
}

export type KpiTrend = {
  label: string;
  values: (number | null)[];
  estimated?: boolean;
};

export function hasTrend(values: (number | null)[]) {
  return values.some(
    (value, index) =>
      index > 0 && Number.isFinite(value) && Number.isFinite(values[index - 1]),
  );
}

/** A decorative, full-card chart with a gradient below the curve. */
export function MiniTrend({ trend }: { trend?: KpiTrend | null }) {
  const gradientId = useId();
  return (
    <span className={styles.miniTrend} aria-hidden="true" data-kpi-trend>
      {trend && (
        <ResponsiveContainer
          width="100%"
          height="100%"
          minWidth={0}
          minHeight={0}
        >
          <AreaChart
            data={trend.values.map((value) => ({ value }))}
            accessibilityLayer={false}
            margin={{ top: 10, bottom: 0, left: 0, right: 0 }}
          >
            <defs>
              <linearGradient id={gradientId} x1="0" y1="0" x2="0" y2="1">
                <stop
                  offset="0%"
                  stopColor="var(--fq-chart-primary)"
                  stopOpacity={0.15}
                />
                <stop
                  offset="100%"
                  stopColor="var(--fq-chart-primary)"
                  stopOpacity={0.025}
                />
              </linearGradient>
            </defs>
            <YAxis
              hide
              domain={["dataMin", "dataMax"]}
              padding={{ bottom: 8 }}
            />
            <Area
              type="linear"
              dataKey="value"
              baseValue="dataMin"
              stroke="var(--fq-chart-primary)"
              strokeOpacity={0.44}
              strokeWidth={1.5}
              strokeDasharray={trend.estimated ? "4 3" : undefined}
              fill={`url(#${gradientId})`}
              fillOpacity={1}
              connectNulls={false}
              dot={false}
              isAnimationActive={false}
            />
          </AreaChart>
        </ResponsiveContainer>
      )}
    </span>
  );
}

function KpiContents({ item }: { item: KpiTab }) {
  return (
    <span className={styles.kpi} data-tone={item.tone ?? "neutral"}>
      <MetricCard
        {...item}
        variant="inline"
        locale="pt-BR"
        indicator={
          item.tone ? (
            <KpiSignal tone={item.tone} label={item.signalLabel} />
          ) : undefined
        }
      />
      {item.trend !== undefined && (
        <span className={styles.kpiTrendLabel}>
          {item.trend?.label ?? "Série indisponível"}
        </span>
      )}
    </span>
  );
}

export function KpiTabs({
  items,
  value,
  onValueChange,
  children,
  filters,
  mobileFilterLabel = "Filtros",
  mobileDetail,
  onMobileDetailChange,
  label = "Indicadores",
}: {
  items: KpiTab[];
  value: string;
  onValueChange: (value: string) => void;
  children: ReactNode;
  filters?: ReactNode;
  mobileFilterLabel?: string;
  mobileDetail?: boolean;
  onMobileDetailChange?: (open: boolean) => void;
  label?: string;
}) {
  const mobile = useMobileLayout();
  const [mobileTopic, setMobileTopic] = useState<string | null>(null);
  const [filterOpen, setFilterOpen] = useState(false);
  const cards = useRef(new Map<string, HTMLButtonElement>());
  const lastOpened = useRef<string | null>(null);
  const overviewScroll = useRef(0);
  const selected = items.find((item) => item.id === value);
  const detail = (mobileDetail ?? mobileTopic === value) && Boolean(selected);
  useLayoutEffect(() => {
    if (mobile && !detail && lastOpened.current) {
      window.scrollTo({ top: overviewScroll.current, behavior: "instant" });
      cards.current.get(lastOpened.current)?.focus({ preventScroll: true });
      lastOpened.current = null;
    }
  }, [mobile, detail]);
  function openTopic(id: string) {
    overviewScroll.current = window.scrollY;
    lastOpened.current = id;
    setMobileTopic(id);
    onMobileDetailChange?.(true);
    onValueChange(id);
    window.scrollTo({ top: 0, behavior: "instant" });
  }
  if (mobile) {
    if (!detail || !selected)
      return (
        <div className={styles.mobileOverview} role="group" aria-label={label}>
          {items.map((item) => (
            <Button
              key={item.id}
              variant="ghost"
              className={styles.mobileKpi}
              background={<MiniTrend trend={item.trend} />}
              data-tone={item.tone ?? "neutral"}
              ref={(node) => {
                if (node) cards.current.set(item.id, node);
                else cards.current.delete(item.id);
              }}
              onClick={() => openTopic(item.id)}
            >
              <span className={styles.mobileKpiContent}>
                <KpiContents item={item} />
                <ChevronRight
                  size={18}
                  className={styles.mobileKpiArrow}
                  aria-hidden="true"
                />
              </span>
            </Button>
          ))}
        </div>
      );
    return (
      <section
        className={`${styles.kpiFrame} ${styles.mobileDetail}`}
        data-tone={selected.tone ?? "neutral"}
        aria-label={selected.label}
      >
        <header className={styles.mobileTopicHeader}>
          <Button
            variant="ghost"
            className={styles.mobileBack}
            aria-label="Voltar aos indicadores"
            onClick={() => {
              setMobileTopic(null);
              onMobileDetailChange?.(false);
            }}
          >
            <ArrowLeft size={18} />
          </Button>
          <strong className={styles.mobileTopicTitle}>{selected.label}</strong>
          {filters && (
            <Drawer open={filterOpen} onOpenChange={setFilterOpen}>
              <DrawerTrigger asChild>
                <Button
                  variant="secondary"
                  size="sm"
                  aria-label={`Filtros de ${selected.label}: ${mobileFilterLabel}`}
                >
                  <SlidersHorizontal size={16} />
                  {mobileFilterLabel}
                </Button>
              </DrawerTrigger>
              <DrawerContent
                title={`Filtros de ${selected.label}`}
                side="bottom"
                className="fq-system"
                style={{
                  height: "min(720px, calc(100dvh - 16px))",
                  maxHeight: "calc(100dvh - 16px)",
                }}
                bodyClassName={styles.mobileFilterBody}
              >
                <div className={styles.mobileFilterFields}>{filters}</div>
                <Button
                  className={styles.mobileFilterDone}
                  onClick={() => setFilterOpen(false)}
                >
                  Concluir
                </Button>
              </DrawerContent>
            </Drawer>
          )}
        </header>
        {children}
      </section>
    );
  }
  return (
    <Tabs
      value={value}
      onValueChange={onValueChange}
      className={`${styles.kpiFrame} ${styles.desktopKpis}`}
      data-tone={selected?.tone ?? "neutral"}
    >
      <TabsList variant="cards" aria-label={label}>
        {items.map((item) => (
          <TabsTrigger
            key={item.id}
            value={item.id}
            className={styles.desktopKpi}
            background={<MiniTrend trend={item.trend} />}
            data-tone={item.tone ?? "neutral"}
          >
            <KpiContents item={item} />
          </TabsTrigger>
        ))}
      </TabsList>
      <TabsContent value={value} animated={false} className={styles.tabContent}>
        {filters}
        {children}
      </TabsContent>
    </Tabs>
  );
}
