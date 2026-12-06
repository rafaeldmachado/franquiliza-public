"use client";

import { Fragment, useState } from "react";
import { Button } from "@/components/arc/button/button";
import { Checkbox } from "@/components/arc/checkbox/checkbox";
import { Input } from "@/components/arc/input/input";
import { MultiSelect } from "@/components/arc/select/multi-select";
import { Select } from "@/components/arc/select/select";
import { Textarea } from "@/components/arc/textarea/textarea";
import { useMutation, useResource } from "@/hooks/use-resource";
import type { CatalogPresentation, FacetOption, FilterGroup } from "@/lib/storefront";
import { LoadState, SaveState, Section } from "./ui";
import { can, type Store } from "./types";
import s from "./workspace.module.css";

type Settings = {
  presentation: CatalogPresentation;
  fields: { key: string; label: string }[];
};
const none = "_none";
const labelFor = (fields: Settings["fields"], key: string | null) =>
  fields.find((field) => field.key === key)?.label ?? "Nenhum";

type GroupDraft = { id: number; label: string; values: string | string[] };
const groupValues = ({ values }: GroupDraft) =>
  Array.isArray(values) ? values : values.split(/[,\n]/).map((value) => value.trim()).filter(Boolean);

function FilterGroupsForm({ targetLabel, groups, sourceField, fields, endpoint, disabled, onSave }: {
  targetLabel: string;
  groups: FilterGroup[];
  sourceField?: string;
  fields: { value: string; label: string }[];
  endpoint: string;
  disabled: boolean;
  onSave: (groups: FilterGroup[], sourceField: string | null) => void;
}) {
  const [open, setOpen] = useState(false);
  const [source, setSource] = useState(sourceField ?? none);
  const manual = source === none;
  const [draft, setDraft] = useState<GroupDraft[]>(() => groups.map(({ label, values }, id) => ({
    id, label, values: sourceField ? values : values.join(", "),
  })));
  const choices = useResource<{ options: FacetOption[] }>(
    open && !manual && draft.length ? `${endpoint}/options?field=${encodeURIComponent(source)}` : null,
  );
  const [error, setError] = useState("");
  const update = (id: number, fields: Partial<Omit<GroupDraft, "id">>) => {
    setError("");
    setDraft((current) => current.map((group) => group.id === id ? { ...group, ...fields } : group));
  };
  const move = (index: number, offset: number) => {
    setDraft((current) => {
      const next = [...current];
      [next[index], next[index + offset]] = [next[index + offset], next[index]];
      return next;
    });
  };
  return (
    <details onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>Grupos de opções de {targetLabel}</summary>
      <form className={s.form} aria-label={`Grupos de ${targetLabel}`} onSubmit={(event) => {
        event.preventDefault();
        const next = draft.map((group) => ({ label: group.label.trim(), values: groupValues(group) }));
        const titles = next.map(({ label }) => label.toLocaleLowerCase("pt-BR"));
        const choices = next.flatMap(({ values }) => values.map((value) => value.toLocaleLowerCase("pt-BR")));
        if (next.some(({ label, values }) => !label || !values.length || values.length > 80 || values.some((value) => value.length > 120)) ||
          new Set(titles).size !== titles.length || new Set(choices).size !== choices.length) {
          setError("Preencha cada grupo com um nome único e até 80 valores únicos neste filtro.");
          return;
        }
        setError("");
        onSave(next, manual ? null : source);
      }}>
        <Select label="Agrupar por" value={source} disabled={disabled}
          options={[{ value: none, label: "Valores do próprio filtro" }, ...fields]}
          onValueChange={(next) => {
            setSource(next);
            setError("");
            setDraft((current) => current.map((group) => ({ ...group, values: next === none ? "" : [] })));
          }} />
        <p>{manual
          ? "Ordene os grupos e informe os valores como aparecem na vitrine. Os demais ficam em Outros."
          : "Escolha os valores do campo que pertencem a cada grupo. Os demais ficam em Outros."}</p>
        {!manual && draft.length > 0 && (
          <LoadState loading={choices.loading} error={choices.error} retry={choices.reload}>
            {choices.data?.options.length === 0 && <p>Nenhum valor encontrado para este campo no catálogo.</p>}
          </LoadState>
        )}
        {draft.map((group, index) => {
          const selected = groupValues(group);
          const assigned = new Set(draft.filter(({ id }) => id !== group.id).flatMap(groupValues));
          const options = [...new Set([...(choices.data?.options ?? []).map(({ label }) => label), ...selected])]
            .filter((label) => !assigned.has(label))
            .map((label) => ({ value: label, label }));
          return (
            <div className={s.formFields} key={group.id}>
              <Input label={`Nome do grupo ${index + 1}`} value={group.label} maxLength={120} required
                disabled={disabled} onChange={(event) => update(group.id, { label: event.target.value })} />
              {manual ? (
                <Textarea label={`Valores do grupo ${index + 1}`} value={String(group.values)} rows={2} required
                  description="Separe por vírgulas ou quebras de linha."
                  disabled={disabled} onChange={(event) => update(group.id, { values: event.target.value })} />
              ) : (
                <div>
                  <MultiSelect label={`Valores do grupo ${index + 1}`} value={selected}
                    disabled={disabled || !options.length}
                    groups={[{ options }]}
                    onToggle={(value, checked) => update(group.id, {
                      values: checked ? [...selected, value] : selected.filter((choice) => choice !== value),
                    })} />
                  {selected.length > 0 && <p>{selected.join(", ")}</p>}
                </div>
              )}
              <div className={s.actionsEnd}>
                <Button type="button" variant="ghost" disabled={disabled || index === 0} onClick={() => move(index, -1)}>Subir</Button>
                <Button type="button" variant="ghost" disabled={disabled || index === draft.length - 1} onClick={() => move(index, 1)}>Descer</Button>
                <Button type="button" variant="ghost" disabled={disabled}
                  onClick={() => setDraft((current) => current.filter(({ id }) => id !== group.id))}>Remover grupo</Button>
              </div>
            </div>
          );
        })}
        <SaveState error={error} saved={false} />
        <div className={s.actions}>
          <Button type="button" variant="secondary" disabled={disabled || draft.length >= 12}
            onClick={() => setDraft((current) => [...current, {
              id: Math.max(-1, ...current.map(({ id }) => id)) + 1, label: "", values: manual ? "" : [],
            }])}>Adicionar grupo</Button>
          <Button type="submit" loading={disabled}>Salvar grupos</Button>
        </div>
      </form>
    </details>
  );
}

function PresentationForm({
  data,
  endpoint,
  reload,
}: {
  data: Settings;
  endpoint: string;
  reload: () => Promise<void>;
}) {
  const [pendingValue, setPendingValue] = useState<CatalogPresentation>();
  const mutation = useMutation(reload);
  const draft = pendingValue ?? data.presentation;
  const save = async (value: CatalogPresentation) => {
    const multi_select = value.multi_select.filter((key) => value.secondary_filters.includes(key));
    const remembered_filter = value.remembered_filter && multi_select.includes(value.remembered_filter)
      ? value.remembered_filter
      : null;
    const filter_groups = Object.fromEntries(Object.entries(value.filter_groups ?? {})
      .filter(([key, groups]) => (key === value.primary_filter || value.secondary_filters.includes(key)) && groups.length));
    const filter_group_fields = Object.fromEntries(Object.entries(value.filter_group_fields ?? {})
      .filter(([key]) => key in filter_groups));
    const next = {
      ...value, multi_select, remembered_filter, filter_groups, filter_group_fields,
      legacy_storage_namespace: remembered_filter && remembered_filter === draft.remembered_filter ? value.legacy_storage_namespace : null,
    };
    setPendingValue(next);
    await mutation.execute(endpoint, next, "PUT");
    setPendingValue(undefined);
  };
  const fields = data.fields.map(({ key, label }) => ({ value: key, label }));
  const noField = { value: none, label: "Nenhum" };
  const unused = fields.filter(
    ({ value }) =>
      value !== draft.primary_filter &&
      !draft.secondary_filters.includes(value),
  );
  const groupEditor = (key: string) => (
    <FilterGroupsForm
      key={key}
      targetLabel={labelFor(data.fields, key)}
      groups={draft.filter_groups?.[key] ?? []}
      sourceField={draft.filter_group_fields?.[key]}
      fields={fields.filter(({ value }) => value !== key)}
      endpoint={endpoint}
      disabled={mutation.pending}
      onSave={(groups, source) => {
        const filter_group_fields = { ...draft.filter_group_fields };
        if (source && groups.length) filter_group_fields[key] = source;
        else delete filter_group_fields[key];
        void save({ ...draft, filter_group_fields, filter_groups: { ...draft.filter_groups, [key]: groups } });
      }}
    />
  );
  return (
    <div className={s.form}>
      <div className={s.formFields}>
        <Select
          label="Filtro principal"
          disabled={mutation.pending}
          value={draft.primary_filter ?? none}
          options={[
            noField,
            ...fields.filter(
              ({ value }) => !draft.secondary_filters.includes(value),
            ),
          ]}
          onValueChange={(value) =>
            void save({
              ...draft,
              primary_filter: value === none ? null : value,
            })
          }
        />
        <Select
          label="Adição rápida por"
          disabled={mutation.pending}
          value={draft.quick_add ?? none}
          options={[
            noField,
            ...fields.filter(({ value }) => value.startsWith("variant:")),
          ]}
          onValueChange={(value) =>
            void save({ ...draft, quick_add: value === none ? null : value })
          }
        />
        <Select
          label="Lembrar filtro neste navegador"
          disabled={mutation.pending}
          value={draft.remembered_filter ?? none}
          options={[noField, ...fields.filter(({ value }) => draft.multi_select.includes(value))]}
          onValueChange={(value) => void save({
            ...draft, remembered_filter: value === none ? null : value,
          })}
        />
        {draft.remembered_filter && (
          <Input
            key={draft.retention_months}
            label="Prazo em meses"
            type="number"
            min={1}
            max={24}
            defaultValue={draft.retention_months}
            disabled={mutation.pending}
            onBlur={(event) => {
              const months = event.currentTarget.valueAsNumber;
              if (Number.isInteger(months) && months >= 1 && months <= 24 && months !== draft.retention_months) {
                void save({ ...draft, retention_months: months });
              } else {
                event.currentTarget.value = String(draft.retention_months);
              }
            }}
          />
        )}
      </div>
      {draft.primary_filter && groupEditor(draft.primary_filter)}
      {draft.secondary_filters.map((key, index) => (
        <Fragment key={key}>
        <div className={s.actions}>
          <Select
            label={`Filtro adicional ${index + 1}`}
            disabled={mutation.pending}
            value={key}
            options={fields.filter(
              ({ value }) =>
                value === key ||
                unused.some((option) => option.value === value),
            )}
            onValueChange={(value) =>
              void save({
                ...draft,
                secondary_filters: draft.secondary_filters.map(
                  (selected, offset) => (offset === index ? value : selected),
                ),
              })
            }
          />
          <Checkbox
            label="Seleção múltipla"
            disabled={mutation.pending}
            checked={draft.multi_select.includes(key)}
            onCheckedChange={(checked) => void save({
              ...draft,
              multi_select: checked ? [...draft.multi_select, key] : draft.multi_select.filter((value) => value !== key),
            })}
          />
          <Button
            type="button"
            disabled={mutation.pending}
            variant="ghost"
            aria-label={`Remover ${labelFor(data.fields, key)}`}
            onClick={() =>
              void save({
                ...draft,
                secondary_filters: draft.secondary_filters.filter(
                  (_, offset) => offset !== index,
                ),
              })
            }
          >
            Remover
          </Button>
        </div>
        {groupEditor(key)}
        </Fragment>
      ))}
      {unused.length > 0 && draft.secondary_filters.length < 5 && (
        <div className={s.actions}>
          <Button
            type="button"
            disabled={mutation.pending}
            variant="secondary"
            onClick={() =>
              void save({
                ...draft,
                secondary_filters: [
                  ...draft.secondary_filters,
                  unused[0].value,
                ],
              })
            }
          >
            Adicionar filtro
          </Button>
        </div>
      )}
      <SaveState {...mutation} />
    </div>
  );
}

export function CatalogPresentationSettings({
  store,
  endpoint,
}: {
  store: Store;
  endpoint: string;
}) {
  const resource = useResource<Settings>(endpoint);
  return (
    <Section
      title="Filtros e adição rápida"
      description="Use os atributos e classificações do catálogo desta loja. O filtro principal aparece em destaque."
    >
      <LoadState
        error={resource.error}
        loading={!resource.data && resource.loading}
        retry={resource.reload}
      >
        {resource.data &&
          (can(store, "store:write") ? (
            <PresentationForm
              data={resource.data}
              endpoint={endpoint}
              reload={resource.reload}
            />
          ) : (
            <dl className={s.keyValues}>
              <div>
                <dt>Filtro principal</dt>
                <dd>
                  {labelFor(
                    resource.data.fields,
                    resource.data.presentation.primary_filter,
                  )}
                </dd>
              </div>
              <div>
                <dt>Filtros adicionais</dt>
                <dd>
                  {resource.data.presentation.secondary_filters
                    .map((key) => labelFor(resource.data!.fields, key))
                    .join(", ") || "Nenhum"}
                </dd>
              </div>
              <div>
                <dt>Filtro lembrado</dt>
                <dd>{labelFor(resource.data.fields, resource.data.presentation.remembered_filter)}</dd>
              </div>
              <div>
                <dt>Adição rápida por</dt>
                <dd>
                  {labelFor(
                    resource.data.fields,
                    resource.data.presentation.quick_add,
                  )}
                </dd>
              </div>
            </dl>
          ))}
      </LoadState>
    </Section>
  );
}
