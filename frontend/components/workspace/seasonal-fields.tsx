"use client";

import { useId, useState, type FormEvent } from "react";
import { Alert } from "@/components/arc/alert/alert";
import { Button } from "@/components/arc/button/button";
import { DatePicker } from "@/components/arc/date-picker/date-picker";
import { Input } from "@/components/arc/input/input";
import { Select } from "@/components/arc/select/select";
import { DataPanel } from "@/components/system/blocks";
import { calendarDate } from "@/components/system/date-range-filter";
import { useResource } from "@/hooks/use-resource";
import { dateValue } from "./types";
import {
  day,
  monthLabel,
  type Assumptions,
  type Collection,
  type Context,
  type Source,
} from "./seasonal-types";
import s from "./seasonal.module.css";

export function NumberField({
  label,
  value,
  onChange,
  min = 0,
  max,
  step = "any",
  placeholder,
}: {
  label: string;
  value: number | null;
  onChange: (value: number | null) => void;
  min?: number;
  max?: number;
  step?: number | "any";
  placeholder?: string;
}) {
  return (
    <Input
      label={label}
      type="number"
      min={min}
      max={max}
      step={step}
      value={value ?? ""}
      placeholder={placeholder}
      onChange={(event) => {
        const value = event.currentTarget.valueAsNumber;
        onChange(Number.isFinite(value) ? value : null);
      }}
    />
  );
}

function MonthField({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <Input
      label={label}
      type="month"
      required
      value={value.slice(0, 7)}
      onChange={(event) =>
        onChange(event.target.value ? event.target.value + "-01" : "")
      }
    />
  );
}

export function ContextFields({
  context,
  source,
  sources,
  path,
  families,
  onChange,
  onSource,
  onApply,
  pending,
}: {
  context: Context;
  source: Source;
  sources: Source[];
  path: string;
  families: Record<string, string>;
  onChange: (context: Context) => void;
  onSource: (source: Source) => void;
  onApply: () => void;
  pending: boolean;
}) {
  const list = useId();
  const labels = useResource<{ labels: Collection[] }>(
    `${path}/collections?connection=${encodeURIComponent(source.id)}`,
  );
  const [aliasesOpen, setAliasesOpen] = useState(false);
  const [raw, setRaw] = useState("");
  const [alias, setAlias] = useState("");
  const update = <K extends keyof Context>(key: K, value: Context[K]) =>
    onChange({ ...context, [key]: value });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    onApply();
  }
  return (
    <DataPanel
      title="Contexto da simulação"
      span="full"
      help={
        <p>
          O código identifica a coleção do produto. Os meses são definidos pela
          data da venda e podem atravessar anos. Escolha a última janela
          comparável concluída de mesma duração.
        </p>
      }
    >
      <form onSubmit={submit} className={s.stack}>
        <div className={s.fields}>
          <Select
            label="Origem da loja"
            value={source.id}
            disabled={pending}
            onValueChange={(id) => {
              const next = sources.find((item) => item.id === id);
              if (next) onSource(next);
            }}
            options={sources.map((item) => ({
              value: item.id,
              label: item.label,
            }))}
          />
          <DatePicker
            label="Data-base"
            locale="pt-BR"
            value={calendarDate(context.as_of)}
            maxDate={calendarDate(source.as_of)}
            onChange={(value) => value && update("as_of", dateValue(value))}
          />
          <Input
            label="Coleção planejada"
            value={context.season}
            list={list}
            required
            onChange={(event) => update("season", event.target.value)}
            maxLength={120}
          />
          <Input
            label="Coleção comparável"
            value={context.comparable_collection}
            list={list}
            required
            onChange={(event) =>
              update("comparable_collection", event.target.value)
            }
            maxLength={120}
          />
          <MonthField
            label="Primeiro mês de vendas"
            value={context.season_from}
            onChange={(value) => update("season_from", value)}
          />
          <MonthField
            label="Último mês de vendas"
            value={context.season_to}
            onChange={(value) => update("season_to", value)}
          />
          <MonthField
            label="Primeiro mês comparável"
            value={context.comparable_from}
            onChange={(value) => update("comparable_from", value)}
          />
        </div>
        <datalist id={list}>
          {labels.data?.labels
            .filter((label) => label.raw)
            .map((label) => (
              <option key={label.raw} value={label.raw}>
                {label.family ? families[label.family] : "Mapeamento pendente"}
                {label.year ? ` ${label.year}` : " · ano em aberto"}
              </option>
            ))}
        </datalist>
        <div className={s.actions}>
          <span>
            Histórico de {day(source.history_start)} a{" "}
            {day(source.history_through)}
          </span>
          {source.stock && source.stock !== context.as_of && (
            <Button
              type="button"
              variant="secondary"
              onClick={() => update("as_of", source.stock!)}
            >
              Usar estoque de {day(source.stock)}
            </Button>
          )}
          <Button
            type="button"
            variant="secondary"
            onClick={() => setAliasesOpen(!aliasesOpen)}
            aria-expanded={aliasesOpen}
          >
            Códigos e aliases
          </Button>
          <Button type="submit" disabled={pending}>
            {pending ? "Calculando…" : "Calcular cenário"}
          </Button>
        </div>
        {aliasesOpen && (
          <div className={s.stack}>
            {labels.error && (
              <Alert tone="warning" title="Códigos observados indisponíveis">
                <Button
                  variant="secondary"
                  type="button"
                  onClick={labels.reload}
                >
                  Tentar novamente
                </Button>
              </Alert>
            )}
            <div className={s.fields}>
              <Input
                label="Rótulo da origem"
                value={raw}
                list={list}
                onChange={(event) => setRaw(event.target.value)}
                maxLength={120}
              />
              <Input
                label="Código de destino"
                value={alias}
                onChange={(event) => setAlias(event.target.value)}
                maxLength={120}
              />
            </div>
            <div className={s.actions}>
              <Button
                type="button"
                variant="secondary"
                disabled={!raw.trim() || !alias.trim()}
                onClick={() => {
                  update("aliases", {
                    ...context.aliases,
                    [raw.trim().toUpperCase()]: alias.trim().toUpperCase(),
                  });
                  setRaw("");
                  setAlias("");
                }}
              >
                Mapear código
              </Button>
              <span>
                {Object.entries(families)
                  .map(([code, label]) => `${code} · ${label}`)
                  .join(" / ")}
              </span>
            </div>
            {Object.entries(context.aliases).map(([label, target]) => (
              <div className={s.actions} key={label}>
                <span>
                  {label} → {target}
                </span>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    const next = { ...context.aliases };
                    delete next[label];
                    update("aliases", next);
                  }}
                >
                  Remover {label}
                </Button>
              </div>
            ))}
          </div>
        )}
      </form>
    </DataPanel>
  );
}

type NumericAssumption = {
  [K in keyof Assumptions]: Assumptions[K] extends number | null ? K : never;
}[keyof Assumptions];
const settings = {
  forecast: [
    ["new_growth", "Clientes novos observados (%)", -100, 500],
    ["returning_growth", "Clientes recorrentes (%)", -100, 500],
    ["anonymous_growth", "Pedidos anônimos (%)", -100, 500],
    ["frequency_growth", "Compras por cliente (%)", -100, 500],
    ["basket_growth", "Unidades por compra (%)", -100, 500],
    ["inflation", "Inflação de preço (%)", -100, 500],
    ["discount", "Desconto médio (%)", 0, 100],
  ],
  stock: [
    ["reserve", "Reserva adicional de estoque (%)", 0, 100],
    ["reuse", "Parcela reaproveitável (%)", 0, 100],
    ["buffer", "Reserva final sem erro medido (%)", 0, 100],
    ["deep_discount", "Corte de desconto alto (%)", 0, 100],
  ],
  selection: [
    ["budget", "Orçamento de compra (R$)", 0, 1_000_000_000],
    ["sellability_weight", "Peso · Giro observado", 0, 100],
    ["margin_weight", "Peso · Margem estimada", 0, 100],
    ["price_weight", "Peso · Preço de venda", 0, 100],
    ["variety_weight", "Peso · Variedade de modelos", 0, 100],
  ],
} satisfies Record<string, [NumericAssumption, string, number, number][]>;

export function AssumptionFields({
  section,
  context,
  value,
  onChange,
  onApply,
  pending,
}: {
  section: keyof typeof settings;
  context: Context;
  value: Assumptions;
  onChange: (value: Assumptions) => void;
  onApply: () => void;
  pending: boolean;
}) {
  const formId = useId();
  const [expanded, setExpanded] = useState(false);
  const title = {
    forecast: "Premissas de demanda",
    stock: "Reaproveitamento e reserva",
    selection: "Orçamento e pesos",
  }[section];
  const set = <K extends keyof Assumptions>(field: K, change: Assumptions[K]) =>
    onChange({ ...value, [field]: change });
  return (
    <DataPanel
      title={title}
      span="full"
      action={
        <Button
          type="button"
          variant="secondary"
          size="sm"
          aria-controls={formId}
          aria-expanded={expanded}
          onClick={() => setExpanded(!expanded)}
        >
          {expanded ? "Recolher" : "Ajustar"}
        </Button>
      }
      help={
        section === "forecast"
          ? "As variações são premissas sobre o período comparável. Desconto vazio preserva a taxa histórica. Inflação incide no preço bruto e o desconto incide uma vez."
          : section === "stock"
            ? "A reserva adicional é retirada antes da projeção. O reaproveitamento incide no saldo compatível depois das vendas. A reserva final usa o erro de previsão quando há dois testes históricos."
            : "Os pesos são relativos. A variedade acrescenta pontos à primeira unidade de um modelo. Com orçamento, produtos sem custo ficam fora da alocação automática."
      }
    >
      <div id={formId} hidden={!expanded}>
        <form
          className={s.stack}
          onSubmit={(event) => {
            event.preventDefault();
            onApply();
          }}
        >
          <div className={s.fields}>
            {settings[section].map(([field, label, min, max]) => (
              <NumberField
                key={field}
                label={label}
                value={value[field]}
                min={min}
                max={max}
                placeholder={
                  field === "discount"
                    ? "Histórico"
                    : field === "budget"
                      ? "Sem limite informado"
                      : undefined
                }
                onChange={(number) =>
                  set(
                    field,
                    field === "discount" || field === "budget"
                      ? number
                      : (number ?? 0),
                  )
                }
              />
            ))}
            {section === "stock" && (
              <Select
                label="Equivalência do saldo"
                value={value.reuse_mode}
                options={[
                  { value: "model", label: "Referência e grade exata" },
                  { value: "sku", label: "Mesmo SKU e grade exata" },
                ]}
                onValueChange={(mode) =>
                  set("reuse_mode", mode === "sku" ? "sku" : "model")
                }
              />
            )}
          </div>
          {section === "stock" && (
            <>
              {value.promotions.map((event, index) => (
                <div className={s.fields} key={index}>
                  <MonthField
                    label={`Mês do evento ${index + 1}`}
                    value={event.month}
                    onChange={(month) =>
                      set(
                        "promotions",
                        value.promotions.map((item, i) =>
                          i === index ? { ...item, month } : item,
                        ),
                      )
                    }
                  />
                  <NumberField
                    label={`Demanda adicional do evento ${index + 1} (%)`}
                    value={event.lift}
                    max={500}
                    onChange={(lift) =>
                      set(
                        "promotions",
                        value.promotions.map((item, i) =>
                          i === index ? { ...item, lift: lift ?? 0 } : item,
                        ),
                      )
                    }
                  />
                  <Button
                    type="button"
                    variant="ghost"
                    onClick={() =>
                      set(
                        "promotions",
                        value.promotions.filter((_, i) => i !== index),
                      )
                    }
                  >
                    Remover evento {index + 1}
                  </Button>
                </div>
              ))}
              <div className={s.actions}>
                <Button
                  type="button"
                  variant="secondary"
                  disabled={
                    value.promotions.length >= 18 ||
                    !context.season_from ||
                    context.as_of.slice(0, 7) ===
                      context.season_from.slice(0, 7)
                  }
                  onClick={() =>
                    set("promotions", [
                      ...value.promotions,
                      { month: context.as_of.slice(0, 7) + "-01", lift: 0 },
                    ])
                  }
                >
                  Adicionar evento de desconto
                </Button>
              </div>
            </>
          )}
          <div className={s.actions}>
            <Button type="submit" variant="secondary" disabled={pending}>
              {pending ? "Calculando…" : "Recalcular"}
            </Button>
          </div>
        </form>
      </div>
    </DataPanel>
  );
}

export const shortContext = (context: Context) =>
  `${context.season} · ${monthLabel(context.season_from)} a ${monthLabel(context.season_to)} · ${context.comparable_collection} desde ${monthLabel(context.comparable_from)} · data-base ${day(context.as_of)}`;
