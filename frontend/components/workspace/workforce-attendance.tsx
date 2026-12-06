"use client";

import { useState } from "react";
import { Button } from "@/components/arc/button/button";
import { Input } from "@/components/arc/input/input";
import { Select } from "@/components/arc/select/select";
import { MetricCard } from "@/components/arc/metric-card/metric-card";
import { Dialog, DialogContent } from "@/components/arc/dialog/dialog";
import { SortableDataTable } from "@/components/arc/sortable-data-table/sortable-data-table";
import { Alert } from "@/components/arc/alert/alert";
import { useMutation, useResource } from "@/hooks/use-resource";
import { LoadState, SaveState, Section } from "./ui";
import {
  can,
  formatDate,
  localDateTime,
  type Account,
  type Store,
} from "./types";
import {
  instant,
  markLabels,
  minutesLabel,
  type Employee,
  type Mark,
  type Measurements,
} from "./workforce-types";
import s from "./workspace.module.css";
import w from "./workforce.module.css";

const operations = {
  add: "Incluir marcação ausente",
  replace: "Corrigir horário ou tipo",
  ignore: "Desconsiderar marcação",
  restore: "Restaurar marcação original",
};

export function AttendanceMeasurements({
  store,
  account,
  people,
  start,
  end,
}: {
  store: Store;
  account: Account;
  people: Employee[];
  start: string;
  end: string;
}) {
  const base = `/stores/${store.id}/workforce`;
  const report = useResource<Measurements>(
    `${base}/measurements?start=${start}&end=${end}`,
  );
  const mutation = useMutation(report.reload);
  const [editing, setEditing] = useState<Mark | null | undefined>();
  const allowed = can(store, "attendance:correct");
  const name = (subject: string) =>
    subject === account.subject
      ? account.name
      : (people.find((p) => p.subject === subject)?.name ?? "Ex-colaborador");
  const data = report.data;
  const sum = (field: keyof Omit<Measurements["people"][number], "subject">) =>
    data?.people.reduce((n, row) => n + row[field], 0) ?? 0;
  return (
    <LoadState
      error={report.error}
      loading={!data && report.loading}
      retry={report.reload}
    >
      {data && (
        <div className={w.flow}>
          <Section title="Jornada no período">
            <div className={w.metrics}>
              <MetricCard
                locale="pt-BR"
                label="Planejadas"
                value={sum("planned_minutes") / 60}
                decimals={1}
                suffix=" h"
                context="Escala publicada"
                variant="inline"
              />
              <MetricCard
                locale="pt-BR"
                label="Apuradas"
                value={sum("recorded_minutes") / 60}
                decimals={1}
                suffix=" h"
                context="Intervalos fechados após ajustes"
                variant="inline"
              />
              <MetricCard
                locale="pt-BR"
                label="Pendências"
                value={sum("sequence_issues") + sum("open_intervals")}
                decimals={0}
                context="Sequências ou jornadas abertas"
                variant="inline"
              />
            </div>
            <SortableDataTable
              caption="Jornada por colaborador"
              rowKey="subject"
              emptyMessage="Nenhuma jornada no período"
              rows={data.people.map((row) => ({
                ...row,
                name: name(row.subject),
                issues: row.sequence_issues + row.open_intervals,
              }))}
              columns={[
                { key: "name", label: "Colaborador" },
                {
                  key: "planned_minutes",
                  label: "Planejadas",
                  render: (v) => minutesLabel(Number(v)),
                },
                {
                  key: "recorded_minutes",
                  label: "Apuradas",
                  render: (v) => minutesLabel(Number(v)),
                },
                { key: "issues", label: "Pendências", numeric: true },
              ]}
            />
          </Section>
          <SaveState {...mutation} />
          <Section
            title="Marcações originais"
            action={
              allowed ? (
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => {
                    mutation.clear();
                    setEditing(null);
                  }}
                >
                  Incluir marcação ausente
                </Button>
              ) : undefined
            }
          >
            <SortableDataTable
              caption="Marcações originais"
              rowKey="id"
              emptyMessage="Nenhuma marcação no período"
              rows={data.original_marks.map((row) => ({
                ...row,
                name: name(row.subject),
                label: markLabels[row.action],
              }))}
              columns={[
                { key: "name", label: "Colaborador" },
                { key: "label", label: "Registro" },
                {
                  key: "at",
                  label: "Data e hora",
                  render: (v) => formatDate(String(v), store.timezone),
                },
                ...(allowed
                  ? [
                      {
                        key: "id",
                        label: "Ação",
                        sortable: false,
                        render: (_: unknown, row: Mark) => (
                          <Button
                            size="sm"
                            variant="ghost"
                            onClick={() => {
                              mutation.clear();
                              setEditing(row);
                            }}
                          >
                            Ajustar
                          </Button>
                        ),
                      },
                    ]
                  : []),
              ]}
            />
          </Section>
          <Section title="Histórico de ajustes">
            <SortableDataTable
              caption="Histórico de ajustes"
              rowKey="id"
              emptyMessage="Nenhum ajuste no período"
              rows={data.adjustments.map((row) => ({
                ...row,
                name: name(row.subject),
                operation_label: operations[row.operation],
              }))}
              columns={[
                { key: "name", label: "Colaborador" },
                { key: "operation_label", label: "Ajuste" },
                {
                  key: "at",
                  label: "Horário do ajuste",
                  render: (v) =>
                    v ? formatDate(String(v), store.timezone) : "—",
                },
                { key: "reason", label: "Motivo" },
                {
                  key: "created_at",
                  label: "Registrado em",
                  render: (v) => formatDate(String(v), store.timezone),
                },
                ...(allowed
                  ? [
                      {
                        key: "id",
                        label: "Ação",
                        sortable: false,
                        render: (
                          _: unknown,
                          row: Measurements["adjustments"][number],
                        ) =>
                          row.operation === "add" && row.at && row.action ? (
                            <Button
                              size="sm"
                              variant="ghost"
                              onClick={() => {
                                mutation.clear();
                                setEditing({
                                  id: row.id,
                                  subject: row.subject,
                                  at: row.at!,
                                  action: row.action!,
                                  channel: "adjustment",
                                });
                              }}
                            >
                              Revisar inclusão
                            </Button>
                          ) : null,
                      },
                    ]
                  : []),
              ]}
            />
          </Section>
        </div>
      )}
      <Dialog
        open={editing !== undefined}
        onOpenChange={(v) => {
          if (!v) setEditing(undefined);
        }}
      >
        <DialogContent title="Ajustar apuração">
          <SaveState error={mutation.error} saved={false} />
          {editing !== undefined && (
            <AdjustmentForm
              key={editing?.id ?? "new"}
              mark={editing}
              people={people}
              zone={store.timezone}
              pending={mutation.pending}
              onSave={async (body) => {
                if (await mutation.execute(base + "/adjustments", body))
                  setEditing(undefined);
              }}
            />
          )}
        </DialogContent>
      </Dialog>
    </LoadState>
  );
}

function AdjustmentForm({
  mark,
  people,
  zone,
  pending,
  onSave,
}: {
  mark: Mark | null;
  people: Employee[];
  zone: string;
  pending: boolean;
  onSave: (body: object) => Promise<void>;
}) {
  const [operation, setOperation] = useState(mark ? "replace" : "add");
  const [subject, setSubject] = useState(people[0]?.subject ?? "");
  const [action, setAction] = useState(mark?.action ?? "start");
  const [error, setError] = useState("");
  const edited = operation === "replace" || operation === "add";
  return (
    <form
      className={s.form}
      onSubmit={(e) => {
        e.preventDefault();
        setError("");
        const values = new FormData(e.currentTarget);
        let at: string | null = null;
        if (edited) {
          try {
            at = instant(values.get("at"), zone);
          } catch {
            setError("Informe um horário válido no fuso da loja.");
            return;
          }
        }
        void onSave({
          operation,
          event_id: mark?.id ?? null,
          subject: mark ? null : subject,
          action: edited ? action : null,
          at,
          reason: values.get("reason"),
        });
      }}
    >
      {error && (
        <Alert tone="danger" title="Horário inválido">
          {error}
        </Alert>
      )}
      {mark ? (
        <p>
          {markLabels[mark.action]} · {formatDate(mark.at, zone)}
        </p>
      ) : (
        <Select
          label="Colaborador"
          value={subject}
          onValueChange={setSubject}
          options={people.map((p) => ({ value: p.subject, label: p.name }))}
        />
      )}
      {mark && (
        <Select
          label="Tipo de ajuste"
          value={operation}
          onValueChange={setOperation}
          options={Object.entries(operations)
            .filter(([value]) => value !== "add")
            .map(([value, label]) => ({ value, label }))}
        />
      )}
      {edited && (
        <>
          <Select
            label="Marcação"
            value={action}
            onValueChange={(v) => setAction(v as keyof typeof markLabels)}
            options={Object.entries(markLabels).map(([value, label]) => ({
              value,
              label,
            }))}
          />
          <Input
            label="Horário de referência"
            name="at"
            type="datetime-local"
            defaultValue={mark ? localDateTime(mark.at, zone) : undefined}
            required
          />
        </>
      )}
      <Input
        label="Motivo do ajuste"
        name="reason"
        minLength={3}
        maxLength={500}
        required
      />
      <Button type="submit" loading={pending} disabled={!mark && !subject}>
        Registrar ajuste
      </Button>
    </form>
  );
}
