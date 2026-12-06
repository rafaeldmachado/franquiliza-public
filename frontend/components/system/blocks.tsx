"use client";

import { useId, type ReactNode } from "react";
import {
  CheckCircle2,
  TriangleAlert,
  CircleAlert,
  CircleMinus,
  Info,
} from "lucide-react";
import { Button } from "@/components/arc/button/button";
import {
  Dialog,
  DialogContent,
  DialogTrigger,
} from "@/components/arc/dialog/dialog";
import { Tooltip } from "@/components/arc/tooltip/tooltip";
import { Select, type SelectProps } from "@/components/arc/select/select";
import styles from "./blocks.module.css";

export type MetricTone = "neutral" | "positive" | "warning" | "negative";
/** Help stays beside the decision; click/touch/keyboard opens the same accessible explanation. */
export function ContextHelp({
  label,
  summary,
  children,
}: {
  label: string;
  summary?: string;
  children: ReactNode;
}) {
  const immediate =
    summary ??
    (typeof children === "string"
      ? children.split(/(?<=[.!?])\s/)[0]
      : `Informações sobre ${label.toLocaleLowerCase("pt-BR")}.`);
  return (
    <Dialog>
      <Tooltip content={immediate} side="top">
        <DialogTrigger asChild>
          <Button
            size="sm"
            variant="ghost"
            aria-label={`Sobre ${label}`}
            className={styles.help}
          >
            <Info size={14} />
          </Button>
        </DialogTrigger>
      </Tooltip>
      <DialogContent title={label} data-fq-system aria-describedby={undefined}>
        {children}
      </DialogContent>
    </Dialog>
  );
}

export function FilterSelect(props: SelectProps) {
  return <Select {...props} labelHidden contentClassName="fq-system" />;
}

export function FilterBar({
  children,
  trailing,
  label = "Filtros",
}: {
  children: ReactNode;
  trailing?: ReactNode;
  label?: string;
}) {
  return (
    <div role="group" aria-label={label} className={styles.filterBar}>
      <div className={styles.filters}>
        {children}
        {trailing && <div className={styles.trailing}>{trailing}</div>}
      </div>
    </div>
  );
}

/** Shared analytical block. A panel is a task boundary, not a default wrapper for every element. */
export function DataPanel({
  title,
  metric,
  detail,
  help,
  action,
  children,
  span = "half",
}: {
  title: string;
  metric?: ReactNode;
  detail?: ReactNode;
  help?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  span?: "third" | "half" | "twoThirds" | "full";
}) {
  const id = useId();
  return (
    <section aria-labelledby={id} className={styles.panel} data-span={span}>
      <header className={styles.panelHeader}>
        <div className={styles.panelTitle}>
          <h2 id={id}>{title}</h2>
          {help && <ContextHelp label={title}>{help}</ContextHelp>}
        </div>
        {action}
      </header>
      {(metric != null || detail) && (
        <div className={styles.readout}>
          {metric != null && <strong>{metric}</strong>}
          {detail && <span>{detail}</span>}
        </div>
      )}
      {children}
    </section>
  );
}

export function AnalysisGrid({
  children,
  inset = true,
}: {
  children: ReactNode;
  inset?: boolean;
}) {
  return (
    <div className={styles.grid} data-inset={inset}>
      {children}
    </div>
  );
}

const signals = {
  positive: { Icon: CheckCircle2, label: "Bom" },
  warning: { Icon: TriangleAlert, label: "Atenção" },
  negative: { Icon: CircleAlert, label: "Risco" },
  neutral: { Icon: CircleMinus, label: "Sem referência" },
};

export function StatusValue({
  tone,
  children,
}: {
  tone: MetricTone;
  children: ReactNode;
}) {
  const { Icon } = signals[tone];
  return (
    <span className={styles.status} data-tone={tone}>
      <Icon size={14} aria-hidden="true" />
      {children}
    </span>
  );
}

export function KpiSignal({
  tone,
  label,
}: {
  tone: MetricTone;
  label?: string;
}) {
  const { Icon, label: defaultLabel } = signals[tone];
  return (
    <span className={styles.kpiSignal} data-tone={tone}>
      <Icon size={14} aria-hidden="true" />
      <span>{label ?? defaultLabel}</span>
    </span>
  );
}

export function Breakdown({
  rows,
  valueLabel = "Valor",
}: {
  rows: {
    label: string;
    value: number;
    formatted: string;
    color?: string;
    segments?: { value: number; color?: string }[];
  }[];
  valueLabel?: string;
}) {
  const maximum = Math.max(1, ...rows.map((row) => Math.abs(row.value)));
  return (
    <dl className={styles.breakdown} aria-label={valueLabel}>
      {rows.map((row) => (
        <div key={row.label}>
          <dt>{row.label}</dt>
          <dd>{row.formatted}</dd>
          <span aria-hidden="true" className={styles.barTrack}>
            {(row.segments ?? [row]).filter(({ value }) => value !== 0).map(({ value, color }, index) => (
              <span
                key={index}
                style={{
                  width: `${(Math.abs(value) / maximum) * 100}%`,
                  background: color,
                }}
              />
            ))}
          </span>
        </div>
      ))}
    </dl>
  );
}
