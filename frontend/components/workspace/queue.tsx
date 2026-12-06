"use client";

import { useState } from "react";
import { Button } from "@/components/arc/button/button";
import { Input } from "@/components/arc/input/input";
import { Select } from "@/components/arc/select/select";
import { Switch } from "@/components/arc/switch/switch";
import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@/components/arc/tabs/tabs";
import {
  DateRangeFilter,
  useSavedDateRange,
} from "@/components/system/date-range-filter";
import { useResource, useMutation } from "@/hooks/use-resource";
import { api } from "@/lib/api";
import { floorPath } from "@/lib/floor-auth";
import {
  ExternalAction,
  LoadState,
  PageHeading,
  SaveState,
  Section,
} from "./ui";
import { QueueBoard } from "./queue-floor";
import { QueueHistory } from "./queue-history";
import { QueueIndicators, useQueueMetrics } from "./queue-indicators";
import { can, localDateTime, type Store } from "./types";
import {
  type QueueConfig,
  type QueueHistoryEvent,
  type QueueReason,
  type FloorState,
} from "./queue-types";
import s from "./workspace.module.css";
import styles from "./queue.module.css";

const rotationOptions = [
  { value: "move_end", label: "Ir para o fim da fila" },
  { value: "keep_position", label: "Manter a posição" },
];
const pauseOptions = [
  { value: "resume_position", label: "Voltar à mesma posição" },
  rotationOptions[0],
];
const strategyOptions = [
  { value: "round_robin", label: "Rodízio · vai para o fim" },
  { value: "fifo", label: "FIFO · mantém a posição" },
];
const reasonRotationOptions = [
  { value: "default", label: "Seguir a estratégia da fila" },
  ...rotationOptions,
];
const noteOptions = [
  { value: "disabled", label: "Sem observação" },
  { value: "optional", label: "Observação opcional" },
  { value: "required", label: "Observação obrigatória" },
];
const optionLabel = (options: typeof rotationOptions, value: unknown) =>
  options.find((item) => item.value === value)?.label ?? "—";
const onOff = (on: string, off: string) => (value: unknown) =>
  value === undefined ? "—" : value ? on : off;
const changes: {
  key: keyof QueueConfig;
  label: string;
  format: (value: unknown) => string;
}[] = [
  {
    key: "strategy",
    label: "Estratégia",
    format: (v) => optionLabel(strategyOptions, v),
  },
  {
    key: "pause_behavior",
    label: "Ao voltar da pausa",
    format: (v) => optionLabel(pauseOptions, v),
  },
  {
    key: "sale_behavior",
    label: "Após uma venda",
    format: (v) => optionLabel(rotationOptions, v),
  },
  {
    key: "lost_behavior",
    label: "Após um atendimento sem venda",
    format: (v) => optionLabel(rotationOptions, v),
  },
  { key: "reset_hour", label: "Hora de reinício", format: (v) => `${v}h` },
  {
    key: "lost_reasons",
    label: "Motivos sem venda",
    format: (v) => (Array.isArray(v) && v.length ? v.join(", ") : "—"),
  },
  {
    key: "floor_enabled",
    label: "Tela da loja",
    format: onOff("Habilitada", "Desabilitada"),
  },
  {
    key: "in_attendance_terminal",
    label: "Terminal de presença",
    format: onOff("Exibe a fila", "Não exibe a fila"),
  },
];
const same = (a: unknown, b: unknown) =>
  JSON.stringify(a) === JSON.stringify(b);

function QueueSettings({
  config,
  pending,
  onSave,
}: {
  config: QueueConfig;
  pending: boolean;
  onSave: (config: QueueConfig) => Promise<boolean>;
}) {
  const [values, setValues] = useState(config);
  const next = {
    ...values,
    reasons: values.reasons.map((reason) => ({
      ...reason,
      label: reason.label.trim(),
      note_label:
        reason.note_mode === "disabled" ? "" : reason.note_label.trim(),
    })),
  };
  const names = next.reasons.map(({ label }) =>
    label.toLocaleLowerCase("pt-BR"),
  );
  const invalid =
    names.some((name) => !name) || new Set(names).size !== names.length;
  const dirty = !same(next, config);
  function editReason(id: string, change: Partial<QueueReason>) {
    setValues((previous) => ({
      ...previous,
      reasons: previous.reasons.map((reason) =>
        reason.id === id ? { ...reason, ...change } : reason,
      ),
    }));
  }
  return (
    <form
      className={s.form}
      onSubmit={(e) => {
        e.preventDefault();
        if (!invalid && dirty) void onSave(next);
      }}
    >
      <div className={s.formFields}>
        <Switch
          label="Tela da loja habilitada"
          checked={values.floor_enabled}
          onCheckedChange={(on) =>
            setValues((previous) => ({ ...previous, floor_enabled: on }))
          }
        />
        <Switch
          label="Exibir no terminal de presença"
          checked={values.floor_enabled && values.in_attendance_terminal}
          disabled={!values.floor_enabled}
          onCheckedChange={(on) =>
            setValues((previous) => ({
              ...previous,
              in_attendance_terminal: on,
            }))
          }
        />
        <Select
          label="Estratégia da fila"
          value={values.strategy}
          options={strategyOptions}
          onValueChange={(value) =>
            setValues((previous) => ({
              ...previous,
              strategy: value as QueueConfig["strategy"],
            }))
          }
        />
        <Select
          label="Ao voltar da pausa"
          value={values.pause_behavior}
          options={pauseOptions}
          onValueChange={(value) =>
            setValues((previous) => ({
              ...previous,
              pause_behavior: value as QueueConfig["pause_behavior"],
            }))
          }
        />
        <Input
          type="number"
          label="Hora de reinício da fila (0 a 23)"
          required
          min={0}
          max={23}
          value={Number.isNaN(values.reset_hour) ? "" : values.reset_hour}
          onChange={(e) =>
            setValues((previous) => ({
              ...previous,
              reset_hour: e.target.valueAsNumber,
            }))
          }
        />
      </div>
      <div className={styles.reasonSettings}>
        <h3>Motivos de atendimento</h3>
        {values.reasons.map((reason, index) => (
          <fieldset key={reason.id} className={styles.reasonSettingsRow}>
            <legend>{reason.label.trim() || "Novo motivo"}</legend>
            <Input
              label="Nome do motivo"
              value={reason.label}
              required
              maxLength={80}
              error={
                names[index] &&
                names.indexOf(names[index]) !== names.lastIndexOf(names[index])
                  ? "Use um nome diferente para cada motivo."
                  : undefined
              }
              onChange={(event) =>
                editReason(reason.id, { label: event.target.value })
              }
            />
            <Select
              label="Resultado"
              value={reason.success ? "success" : "unsuccessful"}
              options={[
                { value: "success", label: "Com sucesso" },
                { value: "unsuccessful", label: "Sem sucesso" },
              ]}
              onValueChange={(value) =>
                editReason(reason.id, { success: value === "success" })
              }
            />
            <Select
              label="Observação"
              value={reason.note_mode}
              options={noteOptions}
              onValueChange={(value) =>
                editReason(reason.id, {
                  note_mode: value as QueueReason["note_mode"],
                })
              }
            />
            <Select
              label="Posição após atendimento"
              value={reason.rotation ?? "default"}
              options={reasonRotationOptions}
              onValueChange={(value) =>
                editReason(reason.id, {
                  rotation:
                    value === "default"
                      ? null
                      : (value as QueueReason["rotation"]),
                })
              }
            />
            {reason.note_mode !== "disabled" && (
              <Input
                label="Instrução da observação (opcional)"
                value={reason.note_label}
                maxLength={120}
                onChange={(event) =>
                  editReason(reason.id, { note_label: event.target.value })
                }
              />
            )}
            <Button
              type="button"
              variant="ghost"
              className={styles.removeReason}
              disabled={values.reasons.length === 1 || pending}
              onClick={() =>
                setValues((previous) => ({
                  ...previous,
                  reasons: previous.reasons.filter(
                    (item) => item.id !== reason.id,
                  ),
                }))
              }
            >
              Remover motivo
            </Button>
          </fieldset>
        ))}
        <Button
          type="button"
          variant="secondary"
          disabled={values.reasons.length >= 30 || pending}
          onClick={() => {
            const id = crypto.randomUUID();
            setValues((previous) => ({
              ...previous,
              reasons: [
                ...previous.reasons,
                {
                  id,
                  label: "",
                  success: false,
                  note_mode: "optional",
                  note_label: "",
                  rotation: null,
                },
              ],
            }));
          }}
        >
          Adicionar motivo
        </Button>
      </div>
      <div className={s.actionsEnd}>
        <Button
          type="button"
          variant="secondary"
          onClick={() => setValues(config)}
          disabled={!dirty || pending}
        >
          Cancelar
        </Button>
        <Button type="submit" loading={pending} disabled={!dirty || invalid}>
          Salvar configuração
        </Button>
      </div>
    </form>
  );
}

function ConfigChanges({ data: { before, after } }: QueueHistoryEvent) {
  if (!before || !after) return null;
  const previous = new Map(before.reasons?.map((item) => [item.id, item]));
  const updated = new Map(after.reasons?.map((item) => [item.id, item]));
  const ids = new Set([...previous.keys(), ...updated.keys()]);
  return (
    <ul className={styles.changes}>
      {changes.map(
        ({ key, label, format }) =>
          !same(before[key], after[key]) && (
            <li key={key}>
              {label} · {format(before[key])} → {format(after[key])}
            </li>
          ),
      )}
      {[...ids].map((id) => {
        const from = previous.get(id);
        const to = updated.get(id);
        if (same(from, to)) return null;
        return (
          <li key={id}>
            {reasonSummary(from)} → {reasonSummary(to)}
          </li>
        );
      })}
    </ul>
  );
}

function reasonSummary(reason?: QueueReason) {
  if (!reason) return "—";
  return [
    reason.label,
    reason.success ? "Com sucesso" : "Sem sucesso",
    optionLabel(noteOptions, reason.note_mode),
    reason.note_label,
    optionLabel(reasonRotationOptions, reason.rotation ?? "default"),
  ]
    .filter(Boolean)
    .join(" · ");
}

function QueueConfiguration({
  path,
  config,
}: {
  path: string;
  config: ReturnType<typeof useResource<QueueConfig>>;
}) {
  const mutation = useMutation(config.reload);
  return (
    <Section title="Configurações da fila">
      <SaveState {...mutation} />
      <LoadState
        loading={!config.data && config.loading}
        error={config.error}
        retry={config.reload}
      >
        {config.data && (
          <QueueSettings
            key={config.data.version}
            config={config.data}
            pending={mutation.pending}
            onSave={(value) => mutation.execute(path + "/config", value, "PUT")}
          />
        )}
      </LoadState>
    </Section>
  );
}

function QueueOverview({
  path,
  board,
  store,
  subject,
}: {
  path: string;
  board: ReturnType<typeof useResource<FloorState>>;
  store: Store;
  subject: string;
}) {
  const clock = localDateTime(new Date().toISOString(), store.timezone).slice(
    0,
    10,
  );
  const [range, setRange, ready] = useSavedDateRange(
    JSON.stringify([subject, store.tenant_id, store.id, "queue"]),
    clock,
    "this_month",
  );
  const metrics = useQueueMetrics(store.id, ready ? range : null);
  return (
    <div className={s.stack}>
      <QueueBoard
        path={path + "/board"}
        request={api}
        queue={board}
        onChange={metrics.reload}
      />
      <QueueIndicators
        resource={metrics}
        filter={
          <DateRangeFilter value={range} onChange={setRange} clock={clock} />
        }
      />
    </div>
  );
}

export function Queue({ store, subject }: { store: Store; subject: string }) {
  const path = `/stores/${store.id}/queue`;
  const link = (
    <ExternalAction href={floorPath(store.id)}>
      Abrir tela da loja
    </ExternalAction>
  );
  const managesQueue = can(store, "queue:write");
  const operatesQueue = can(store, "queue:write", true);
  const config = useResource<QueueConfig>(
    managesQueue ? path + "/config" : null,
  );
  const board = useResource<FloorState>(
    operatesQueue ? path + "/board" : null,
    5000,
  );
  const floorEnabled =
    config.data?.floor_enabled ?? board.data?.floor_enabled ?? !operatesQueue;
  return (
    <>
      <PageHeading
        title="Lista da vez"
        action={operatesQueue && floorEnabled ? link : undefined}
        description="A tela da loja usa uma sessão compartilhada. No histórico, cada ação identifica a conta da sessão e o vendedor selecionado."
      />
      {managesQueue ? (
        <Tabs defaultValue="queue">
          <TabsList aria-label="Lista da vez">
            <TabsTrigger value="queue">Fila</TabsTrigger>
            <TabsTrigger value="config">Configuração</TabsTrigger>
            <TabsTrigger value="history">Histórico</TabsTrigger>
          </TabsList>
          <TabsContent value="queue" animated={false}>
            <QueueOverview
              path={path}
              store={store}
              subject={subject}
              board={board}
            />
          </TabsContent>
          <TabsContent value="config" animated={false}>
            <QueueConfiguration path={path} config={config} />
          </TabsContent>
          <TabsContent value="history" animated={false}>
            <QueueHistory
              path={path + "/history"}
              timezone={store.timezone}
              title="Histórico de ações"
              ConfigDetails={ConfigChanges}
            />
          </TabsContent>
        </Tabs>
      ) : operatesQueue ? (
        <QueueOverview
          path={path}
          store={store}
          subject={subject}
          board={board}
        />
      ) : (
        <Section title="Lista da loja">{link}</Section>
      )}
    </>
  );
}
