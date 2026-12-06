"use client";

import type { ReactNode } from "react";
import { ListOrdered } from "lucide-react";
import { EmptyState } from "@/components/arc/empty-state/empty-state";
import { MetricCard } from "@/components/arc/metric-card/metric-card";
import { Breakdown, FilterBar } from "@/components/system/blocks";
import type { SavedDateRange } from "@/components/system/date-range-filter";
import { useResource } from "@/hooks/use-resource";
import type { QueueMetrics } from "./queue-types";
import { LoadState, Section } from "./ui";
import styles from "./queue.module.css";

const count = new Intl.NumberFormat("pt-BR");

export function useQueueMetrics(storeId: string, range: SavedDateRange | null) {
  return useResource<QueueMetrics>(
    range
      ? `/stores/${storeId}/queue/metrics?${new URLSearchParams({ start: range.start, end: range.end })}`
      : null,
    30000,
  );
}

export function QueueIndicators({
  resource,
  filter,
}: {
  resource: ReturnType<typeof useQueueMetrics>;
  filter?: ReactNode;
}) {
  const { data, loading, error, reload } = resource;
  return (
    <Section
      title="Indicadores da Lista da vez"
      description="A conversão divide os atendimentos com sucesso pelo total registrado. A classificação é a registrada no atendimento. Ações desfeitas ficam fora da contagem."
    >
      {filter && (
        <FilterBar label="Período da Lista da vez">{filter}</FilterBar>
      )}
      <LoadState loading={!data && loading} error={error} retry={reload}>
        {data && (
          <>
            {data.total > 0 && (
              <MetricCard
                label="Conversão"
                value={(data.successes / data.total) * 100}
                context={`${count.format(data.successes)} de ${count.format(data.total)} atendimentos com sucesso`}
                suffix="%"
                decimals={1}
                locale="pt-BR"
                variant="inline"
              />
            )}
            {data.reasons.length ? (
              <div className={styles.reasonBreakdown}>
                {[true, false].map((success) => {
                  const reasons = data.reasons.filter(
                    (reason) => reason.success === success,
                  );
                  if (!reasons.length) return null;
                  const title = success
                    ? "Motivos com sucesso"
                    : "Motivos sem sucesso";
                  return (
                    <div key={title}>
                      <h3>{title}</h3>
                      <Breakdown
                        valueLabel={title}
                        rows={reasons.map((reason) => ({
                          label: reason.label,
                          value: reason.count,
                          formatted: count.format(reason.count),
                        }))}
                      />
                    </div>
                  );
                })}
              </div>
            ) : (
              <EmptyState
                icon={<ListOrdered aria-hidden="true" />}
                title="Nenhum atendimento no período"
                description="Os motivos aparecem após o registro de atendimentos."
              />
            )}
          </>
        )}
      </LoadState>
    </Section>
  );
}
