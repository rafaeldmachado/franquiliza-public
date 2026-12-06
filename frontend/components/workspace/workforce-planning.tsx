"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { useMutation, useResource } from "@/hooks/use-resource";
import { Button } from "@/components/arc/button/button";
import { Input } from "@/components/arc/input/input";
import { Badge } from "@/components/arc/badge/badge";
import { Select } from "@/components/arc/select/select";
import { Checkbox } from "@/components/arc/checkbox/checkbox";
import { Dialog, DialogContent } from "@/components/arc/dialog/dialog";
import { MetricCard } from "@/components/arc/metric-card/metric-card";
import { SortableDataTable } from "@/components/arc/sortable-data-table/sortable-data-table";
import { Alert } from "@/components/arc/alert/alert";
import { ConfirmDialog, LoadState, SaveState, Section } from "./ui";
import { ShiftForm, type ShiftValues } from "./shift-form";
import { formatDate, type Shift, type Store } from "./types";
import {
  absenceLabels,
  minutesLabel,
  warningLabels,
  type Configuration,
  type Coverage,
  type Planning,
  type Policy,
} from "./workforce-types";
import s from "./workspace.module.css";
import w from "./workforce.module.css";

export function ShiftList({
  shifts,
  name,
  store,
  action,
}: {
  shifts: Shift[];
  name: (subject: string) => string;
  store: Store;
  action?: (shift: Shift) => React.ReactNode;
}) {
  return (
    <div className={s.table}>
      <SortableDataTable
        caption="Turnos planejados"
        rowKey="id"
        rows={shifts.map((row) => ({ ...row, name: name(row.subject) }))}
        emptyMessage="Nenhum turno no período"
        defaultSort={{ key: "start", direction: "asc" }}
        columns={[
          { key: "name", label: "Colaborador" },
          {
            key: "start",
            label: "Início",
            render: (v) => formatDate(String(v), store.timezone),
          },
          {
            key: "end",
            label: "Fim",
            render: (v) => formatDate(String(v), store.timezone),
          },
          {
            key: "break_minutes",
            label: "Intervalo",
            render: (v, row) =>
              row.break_start
                ? `${v} min · ${formatDate(row.break_start, store.timezone)}`
                : `${v} min`,
          },
          {
            key: "published",
            label: "Situação",
            render: (v) => (
              <Badge tone={v ? "success" : "warning"}>
                {v ? "Publicado" : "Rascunho"}
              </Badge>
            ),
          },
          ...(action
            ? [
                {
                  key: "id",
                  label: "Ações",
                  sortable: false,
                  render: (_: unknown, row: Shift) => action(row),
                },
              ]
            : []),
        ]}
      />
    </div>
  );
}

export function WorkforcePlanning({
  store,
  configuration,
  start,
  end,
}: {
  store: Store;
  configuration: Configuration;
  start: string;
  end: string;
}) {
  const base = `/stores/${store.id}`,
    path = base + "/workforce";
  const plan = useResource<Planning>(
    `${path}/planning?start=${start}&end=${end}`,
  );
  const mutation = useMutation(plan.reload);
  const [editing, setEditing] = useState<Shift>();
  const [cancelling, setCancelling] = useState<Shift>();
  const [creating, setCreating] = useState(false);
  const [mode, setMode] = useState<"swap" | "absence" | "scenario" | null>(
    null,
  );
  const people = configuration.people.map((p) => ({ ...p, role: "" }));
  const [preview, setPreview] = useState<Planning>();
  const [previewError, setPreviewError] = useState("");
  const [previewBusy, setPreviewBusy] = useState(false);
  const name = (id: string) =>
    people.find((p) => p.subject === id)?.name ?? "Ex-colaborador";
  const save = (values: ShiftValues, shift?: Shift) =>
    mutation.execute(
      shift ? `${base}/shifts/${shift.id}` : `${base}/shifts`,
      shift ? { ...values, version: shift.version ?? 1 } : values,
      shift ? "PUT" : "POST",
    );
  const actions = (row: Shift) => (
    <div className={s.actions}>
      <Button
        variant="secondary"
        size="sm"
        onClick={() => {
          mutation.clear();
          setEditing(row);
        }}
      >
        Editar
      </Button>
      <Button
        variant="ghost"
        size="sm"
        disabled={mutation.pending}
        onClick={() => void save({ ...row, published: !row.published }, row)}
      >
        {row.published ? "Voltar a rascunho" : "Publicar"}
      </Button>
      <Button
        variant="ghost"
        size="sm"
        onClick={() => {
          mutation.clear();
          setCancelling(row);
        }}
      >
        Cancelar
      </Button>
    </div>
  );
  const data = plan.data;
  function open(next: typeof mode) {
    mutation.clear();
    setPreviewError("");
    setPreview(undefined);
    setMode(next);
  }
  return (
    <div className={w.flow}>
      <SaveState {...mutation} />
      <div className={s.actions}>
        <Button
          disabled={!people.length}
          onClick={() => {
            mutation.clear();
            setCreating(true);
          }}
        >
          Novo turno
        </Button>
        <Button
          variant="secondary"
          disabled={!people.length}
          onClick={() => open("absence")}
        >
          Registrar ausência
        </Button>
        <Button
          variant="secondary"
          disabled={(data?.shifts.length ?? 0) < 2}
          onClick={() => open("swap")}
        >
          Trocar turnos
        </Button>
        <Button
          variant="secondary"
          disabled={!data}
          onClick={() => open("scenario")}
        >
          Simular cenário
        </Button>
      </div>
      <LoadState
        error={plan.error}
        loading={plan.loading && !plan.data}
        retry={plan.reload}
      >
        {data && (
          <>
            <Section title="Cobertura prevista">
              <CoverageMetrics
                result={data.scenario}
                configured={data.configured}
              />
              {!data.configured && (
                <p>
                  Configure os horários e a equipe mínima para calcular a
                  cobertura.
                </p>
              )}
              {data.warnings.some((row) =>
                row.codes.includes("unplaced_break"),
              ) && (
                <small>
                  Intervalos sem horário definido podem reduzir a cobertura
                  prevista.
                </small>
              )}
              <Gaps result={data.scenario} zone={store.timezone} />
            </Section>
            {!!data.suggestions.length && (
              <Section title="Sugestões de cobertura">
                <SortableDataTable
                  caption="Sugestões de cobertura"
                  rowKey="id"
                  rows={data.suggestions}
                  columns={[
                    { key: "name", label: "Colaborador" },
                    {
                      key: "start",
                      label: "Início",
                      render: (v) => formatDate(String(v), store.timezone),
                    },
                    {
                      key: "end",
                      label: "Fim",
                      render: (v) => formatDate(String(v), store.timezone),
                    },
                    {
                      key: "id",
                      label: "Ação",
                      sortable: false,
                      render: (_, row) => (
                        <Button
                          size="sm"
                          variant="secondary"
                          onClick={() => {
                            mutation.clear();
                            setEditing({ ...row, id: "", published: false });
                          }}
                        >
                          Revisar rascunho
                        </Button>
                      ),
                    },
                  ]}
                />
              </Section>
            )}
            <Section title="Escala">
              <ShiftList
                shifts={data.shifts}
                name={name}
                store={store}
                action={actions}
              />
            </Section>
            <Section title="Carga planejada e alertas">
              <SortableDataTable
                caption="Carga planejada"
                rowKey="subject"
                rows={data.hours}
                emptyMessage="Nenhuma jornada planejada"
                columns={[
                  { key: "name", label: "Colaborador" },
                  {
                    key: "planned_minutes",
                    label: "Carga planejada",
                    render: (v) => minutesLabel(Number(v)),
                  },
                ]}
              />
              <Warnings data={data} name={name} zone={store.timezone} />
            </Section>
            <Section title="Ausências">
              <SortableDataTable
                caption="Ausências cadastradas"
                rowKey="id"
                rows={data.absences.map((row) => ({
                  ...row,
                  name: name(row.subject),
                }))}
                emptyMessage="Nenhuma ausência no período"
                columns={[
                  { key: "name", label: "Colaborador" },
                  {
                    key: "category",
                    label: "Tipo",
                    render: (v) => absenceLabels[String(v)],
                  },
                  {
                    key: "start",
                    label: "De",
                    render: (v) => String(v).split("-").reverse().join("/"),
                  },
                  {
                    key: "end",
                    label: "Até",
                    render: (v) => String(v).split("-").reverse().join("/"),
                  },
                  {
                    key: "id",
                    label: "Ação",
                    sortable: false,
                    render: (_, row) => (
                      <Button
                        variant="ghost"
                        size="sm"
                        disabled={mutation.pending}
                        onClick={() =>
                          void mutation.execute(
                            `${path}/absences/${row.id}?version=${row.version}`,
                            undefined,
                            "DELETE",
                          )
                        }
                      >
                        Cancelar ausência
                      </Button>
                    ),
                  },
                ]}
              />
            </Section>
          </>
        )}
      </LoadState>
      <Dialog
        open={creating || Boolean(editing)}
        onOpenChange={(value) => {
          if (!value) {
            setCreating(false);
            setEditing(undefined);
          }
        }}
      >
        <DialogContent title={editing?.id ? "Editar turno" : "Novo turno"}>
          <SaveState error={mutation.error} saved={false} />
          <ShiftForm
            key={editing?.id || (editing?.start ?? "new")}
            people={people}
            shift={editing}
            timeZone={store.timezone}
            pending={mutation.pending}
            onSave={async (values) => {
              const ok = await save(values, editing?.id ? editing : undefined);
              if (ok) {
                setCreating(false);
                setEditing(undefined);
              }
              return ok;
            }}
          />
        </DialogContent>
      </Dialog>
      <ConfirmDialog
        open={Boolean(cancelling)}
        onOpenChange={(value) => {
          if (!value) setCancelling(undefined);
        }}
        title="Cancelar turno?"
        description="O cancelamento fica no histórico da escala."
        confirmLabel="Cancelar turno"
        pending={mutation.pending}
        error={mutation.error}
        onConfirm={async () => {
          if (!cancelling) return false;
          const ok = await mutation.execute(
            `${base}/shifts/${cancelling.id}?version=${cancelling.version ?? 1}`,
            undefined,
            "DELETE",
          );
          if (ok) setCancelling(undefined);
          return ok;
        }}
      />
      <Dialog
        open={Boolean(mode)}
        onOpenChange={(value) => {
          if (!value) setMode(null);
        }}
      >
        <DialogContent
          title={
            mode === "swap"
              ? "Trocar turnos"
              : mode === "absence"
                ? "Registrar ausência"
                : "Simular cenário"
          }
        >
          <SaveState error={mutation.error} saved={false} />
          {mode === "absence" && (
            <AbsenceForm
              people={people}
              pending={mutation.pending}
              onSave={async (body) => {
                if (await mutation.execute(path + "/absences", body))
                  setMode(null);
              }}
            />
          )}
          {mode === "swap" && data && (
            <SwapForm
              shifts={data.shifts}
              name={name}
              zone={store.timezone}
              pending={mutation.pending}
              onSave={async (body) => {
                if (await mutation.execute(path + "/swaps", body))
                  setMode(null);
              }}
            />
          )}
          {mode === "scenario" && data && (
            <ScenarioForm
              people={people}
              name={name}
              zone={store.timezone}
              start={start}
              end={end}
              policy={configuration.policy}
              pending={previewBusy}
              preview={preview}
              error={previewError}
              onPreview={async (body) => {
                setPreviewBusy(true);
                setPreviewError("");
                setPreview(undefined);
                try {
                  setPreview(
                    await api(path + "/scenarios", {
                      method: "POST",
                      body: JSON.stringify({ start, end, ...body }),
                    }),
                  );
                } catch (e) {
                  setPreviewError((e as Error).message);
                } finally {
                  setPreviewBusy(false);
                }
              }}
            />
          )}
        </DialogContent>
      </Dialog>
    </div>
  );
}

function CoverageMetrics({
  result,
  configured,
}: {
  result: Coverage;
  configured: boolean;
}) {
  return (
    <div className={w.metrics}>
      <MetricCard
        locale="pt-BR"
        label="Horas planejadas"
        value={result.planned_minutes / 60}
        decimals={1}
        suffix=" h"
        context="Turnos elegíveis"
        variant="inline"
      />
      <MetricCard
        locale="pt-BR"
        label="Cobertura abaixo do mínimo"
        value={configured ? result.gap_minutes / 60 : null}
        decimals={1}
        suffix=" h"
        context="Duração dos períodos"
        variant="inline"
      />
      <MetricCard
        locale="pt-BR"
        label="Horas de equipe em falta"
        value={configured ? result.missing_staff_minutes / 60 : null}
        decimals={1}
        suffix=" h"
        context="Duração × pessoas faltantes"
        variant="inline"
      />
    </div>
  );
}

function Gaps({ result, zone }: { result: Coverage; zone: string }) {
  if (!result.gaps.length) return null;
  return (
    <SortableDataTable
      caption="Janelas descobertas"
      rowKey={(row) => row.start}
      rows={result.gaps}
      columns={[
        {
          key: "start",
          label: "De",
          render: (v) => formatDate(String(v), zone),
        },
        {
          key: "end",
          label: "Até",
          render: (v) => formatDate(String(v), zone),
        },
        { key: "staffed", label: "Previstos", numeric: true },
        { key: "minimum", label: "Mínimo", numeric: true },
      ]}
    />
  );
}
function Warnings({
  data,
  name,
  zone,
}: {
  data: Planning;
  name: (s: string) => string;
  zone: string;
}) {
  return (
    <SortableDataTable
      caption="Alertas da escala"
      rowKey="shift_id"
      rows={data.warnings.map((row) => ({
        ...row,
        name: name(row.subject),
        messages: row.codes
          .map((code) => warningLabels[code] || code)
          .join(" · "),
      }))}
      emptyMessage="Nenhum alerta no período"
      columns={[
        { key: "name", label: "Colaborador" },
        {
          key: "start",
          label: "Turno",
          render: (v) => formatDate(String(v), zone),
        },
        { key: "messages", label: "Revisar" },
      ]}
    />
  );
}

type PersonOption = { subject: string; name: string; role: string };
function AbsenceForm({
  people,
  pending,
  onSave,
}: {
  people: PersonOption[];
  pending: boolean;
  onSave: (body: object) => Promise<void>;
}) {
  const [subject, setSubject] = useState(people[0]?.subject ?? "");
  const [category, setCategory] = useState("vacation");
  return (
    <form
      className={s.form}
      onSubmit={(e) => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        void onSave({
          subject,
          category,
          start: form.get("start"),
          end: form.get("end"),
        });
      }}
    >
      <Select
        label="Colaborador"
        value={subject}
        onValueChange={setSubject}
        options={people.map((p) => ({ value: p.subject, label: p.name }))}
      />
      <Select
        label="Tipo de ausência"
        value={category}
        onValueChange={setCategory}
        options={Object.entries(absenceLabels).map(([value, label]) => ({
          value,
          label,
        }))}
      />
      <Input label="Primeiro dia" name="start" type="date" required />
      <Input label="Último dia" name="end" type="date" required />
      <Button type="submit" loading={pending}>
        Salvar ausência
      </Button>
    </form>
  );
}

function SwapForm({
  shifts,
  name,
  zone,
  pending,
  onSave,
}: {
  shifts: Shift[];
  name: (s: string) => string;
  zone: string;
  pending: boolean;
  onSave: (body: object) => Promise<void>;
}) {
  const future = shifts.filter((row) => Date.parse(row.start) > Date.now());
  const [first, setFirst] = useState("");
  const [second, setSecond] = useState("");
  const [allowed, setAllowed] = useState(false);
  const options = future.map((row) => ({
    value: row.id,
    label: `${name(row.subject)} · ${formatDate(row.start, zone)}`,
  }));
  const a = future.find((r) => r.id === first),
    b = future.find((r) => r.id === second);
  return (
    <form
      className={s.form}
      onSubmit={(e) => {
        e.preventDefault();
        if (!a || !b) return;
        void onSave({
          first_id: a.id,
          second_id: b.id,
          first_version: a.version ?? 1,
          second_version: b.version ?? 1,
          reason: new FormData(e.currentTarget).get("reason"),
          allow_warnings: allowed,
        });
      }}
    >
      <Select
        label="Primeiro turno"
        value={first}
        onValueChange={setFirst}
        options={options}
      />
      <Select
        label="Segundo turno"
        value={second}
        onValueChange={setSecond}
        options={options.filter((row) => row.value !== first)}
      />
      <Input
        label="Motivo da troca"
        name="reason"
        minLength={3}
        maxLength={500}
        required
      />
      <Checkbox
        label="Registrar troca mesmo com alertas de jornada"
        checked={allowed}
        onCheckedChange={(v) => setAllowed(v === true)}
      />
      <Button
        type="submit"
        loading={pending}
        disabled={!a || !b || a.subject === b.subject}
      >
        Confirmar troca
      </Button>
    </form>
  );
}

function ScenarioForm({
  people,
  name,
  zone,
  start,
  end,
  policy,
  pending,
  preview,
  error,
  onPreview,
}: {
  people: PersonOption[];
  name: (s: string) => string;
  zone: string;
  start: string;
  end: string;
  policy: Policy;
  pending: boolean;
  preview?: Planning;
  error: string;
  onPreview: (body: {
    unavailable_subjects: string[];
    policy?: Policy;
    additions: ShiftValues[];
  }) => Promise<void>;
}) {
  const [removed, setRemoved] = useState("");
  const [addition, setAddition] = useState<ShiftValues>();
  const [showForm, setShowForm] = useState(false);
  const [exception, setException] = useState("");
  const [closed, setClosed] = useState(false);
  const [opening, setOpening] = useState({
    start: "09:00",
    end: "18:00",
    minimum: 1,
  });
  const simulate = () =>
    onPreview({
      unavailable_subjects: removed ? [removed] : [],
      additions: addition ? [addition] : [],
      ...(exception
        ? {
            policy: {
              ...policy,
              exceptions: {
                ...policy.exceptions,
                [exception]: closed ? null : opening,
              },
            },
          }
        : {}),
    });
  return (
    <div className={w.flow}>
      <Select
        label="Simular ausência"
        value={removed || "none"}
        onValueChange={(v) => setRemoved(v === "none" ? "" : v)}
        options={[
          { value: "none", label: "Ninguém" },
          ...people.map((p) => ({ value: p.subject, label: p.name })),
        ]}
      />
      <Input
        label="Data com horário simulado"
        type="date"
        min={start}
        max={end}
        value={exception}
        onChange={(e) => setException(e.target.value)}
      />
      {exception && (
        <div className={s.formFields}>
          <Checkbox
            label="Simular loja fechada"
            checked={closed}
            onCheckedChange={(v) => setClosed(v === true)}
          />
          {!closed && (
            <>
              <Input
                label="Abertura simulada"
                type="time"
                value={opening.start}
                onChange={(e) =>
                  setOpening({ ...opening, start: e.target.value })
                }
              />
              <Input
                label="Fechamento simulado"
                type="time"
                value={opening.end}
                onChange={(e) =>
                  setOpening({ ...opening, end: e.target.value })
                }
              />
              <Input
                label="Equipe mínima simulada"
                type="number"
                min={1}
                max={100}
                value={opening.minimum}
                onChange={(e) =>
                  setOpening({ ...opening, minimum: Number(e.target.value) })
                }
              />
            </>
          )}
        </div>
      )}
      <small>
        {start.split("-").reverse().join("/")} a{" "}
        {end.split("-").reverse().join("/")}
      </small>
      {addition && (
        <p>
          {name(addition.subject)} · {formatDate(addition.start, zone)} até{" "}
          {formatDate(addition.end, zone)}
        </p>
      )}
      {showForm ? (
        <ShiftForm
          people={people}
          timeZone={zone}
          draftOnly
          pending={pending}
          onSave={async (values) => {
            setAddition(values);
            setShowForm(false);
            return true;
          }}
        />
      ) : (
        <Button
          variant="secondary"
          onClick={() => setShowForm(true)}
          disabled={!people.length}
        >
          {addition ? "Alterar turno simulado" : "Adicionar turno ao cenário"}
        </Button>
      )}
      <Button loading={pending} onClick={() => void simulate()}>
        Calcular cenário
      </Button>
      {error && (
        <Alert tone="danger" title="Revise o cenário">
          {error}
        </Alert>
      )}
      {preview && (
        <>
          <p>
            Horas de equipe em falta
            {preview.configured
              ? ` · ${minutesLabel(preview.baseline.missing_staff_minutes)} → ${minutesLabel(preview.scenario.missing_staff_minutes)}`
              : " · configure a cobertura"}
          </p>
          <Gaps result={preview.scenario} zone={zone} />
          <Warnings data={preview} name={name} zone={zone} />
        </>
      )}
    </div>
  );
}
