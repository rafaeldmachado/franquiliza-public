"use client";

import { useState } from "react";
import { ClipboardList, PackageSearch } from "lucide-react";
import { Alert } from "@/components/arc/alert/alert";
import { Button } from "@/components/arc/button/button";
import { EmptyState } from "@/components/arc/empty-state/empty-state";
import { Input } from "@/components/arc/input/input";
import { Select } from "@/components/arc/select/select";
import { SortableDataTable } from "@/components/arc/sortable-data-table/sortable-data-table";
import { Textarea } from "@/components/arc/textarea/textarea";
import { ContextHelp, DataPanel } from "@/components/system/blocks";
import { NumberField } from "./seasonal-fields";
import {
  brl,
  day,
  fmt,
  gradeLabel,
  percent,
  type Candidate,
  type DraftSummary,
  type Plan,
  type Ranked,
} from "./seasonal-types";
import s from "./seasonal.module.css";

const similarity = {
  sku: "Mesmo SKU",
  manual: "Comparável informado",
  model: "Mesma referência e grade",
  none: "Sem histórico compatível",
};

function CandidateEvidence({ row }: { row: Ranked }) {
  return (
    <ContextHelp
      label={`Pontuação de ${row.sku}`}
      summary={similarity[row.similarity]}
    >
      <p>
        {similarity[row.similarity]} · {fmt(row.comparable_units)} unidades em{" "}
        {row.comparable_orders} compras do comparável.
      </p>
      {row.evidence.length > 0 && (
        <p>SKUs observados: {row.evidence.join(", ")}.</p>
      )}
      <ul>
        <li>
          Giro relativo ao maior modelo da mesma grade:{" "}
          {percent(row.sellability_score)}.
        </li>
        <li>
          Margem estimada: {percent(row.margin)}. Parcela na pontuação:{" "}
          {percent(row.margin_score)}.
        </li>
        <li>
          Preço líquido relativo ao maior entre candidatos da grade:{" "}
          {percent(row.price_score)}.
        </li>
        <li>
          Pontuação da primeira unidade do modelo: {percent(row.first_score)}.
          Pontuação das demais: {percent(row.score)}.
        </li>
      </ul>
      <p>
        Custo{" "}
        {row.cost_source === "quote"
          ? "informado"
          : row.cost_source === "reference"
            ? "referencial do ERP"
            : "indisponível"}
        . Preço{" "}
        {row.price_source === "quote"
          ? "informado"
          : row.price_source === "catalog"
            ? "de catálogo"
            : row.price_source === "historical"
              ? "do histórico comparável"
              : "indisponível"}
        .
      </p>
    </ContextHelp>
  );
}

export function RankedTable({
  rows,
  amounts,
  onAmount,
  remainingByGrade,
}: {
  rows: Ranked[];
  amounts?: Record<string, number>;
  onAmount?: (sku: string, amount: number) => void;
  remainingByGrade?: Map<string, number>;
}) {
  return (
    <SortableDataTable
      minWidth={860}
      rowKey="sku"
      rows={rows}
      columns={[
        {
          key: "name",
          label: "Produto",
          render: (_, row) => (
            <span className={s.rowHelp}>
              <span>
                {row.name} · {row.sku}
              </span>
              <CandidateEvidence row={row} />
            </span>
          ),
        },
        {
          key: "grade",
          label: "Grade",
          render: (_, row) => {
            const remaining = remainingByGrade?.get(JSON.stringify(row.grade));
            return (
              <>
                {gradeLabel(row.grade)}
                {remaining !== undefined && (
                  <small className={s.gradeBalance}>
                    {remaining < 0
                      ? `${fmt(-remaining)} unid. acima da meta`
                      : `${fmt(remaining)} unid. por alocar`}
                  </small>
                )}
              </>
            );
          },
        },
        {
          key: "first_score",
          label: "Pontuação inicial",
          render: (_, row) => percent(row.first_score),
          sortable: true,
        },
        {
          key: "price",
          label: "Varejo líquido / un.",
          render: (_, row) => brl(row.price),
          sortable: true,
        },
        {
          key: "cost",
          label: "Custo / un.",
          render: (_, row) => brl(row.cost),
          sortable: true,
        },
        {
          key: "quantity",
          label: "Unidades",
          width: 180,
          render: (_, row) =>
            onAmount ? (
              <NumberField
                label={`Unidades de ${row.sku}`}
                step={1}
                max={row.maximum}
                value={amounts?.[row.sku] ?? 0}
                onChange={(value) => onAmount(row.sku, value ?? 0)}
              />
            ) : (
              fmt(row.quantity)
            ),
        },
      ]}
      emptyMessage="Inclua candidatos para distribuir a meta de compra."
    />
  );
}

const emptyCandidate = {
  sku: "",
  compare_sku: "",
  name: "",
  model: "",
  cost: null,
  price: null,
  maximum: undefined,
};

export function CandidateIntake({
  plan,
  candidates,
  onChange,
  onApply,
  pending,
}: {
  plan?: Plan;
  candidates: Candidate[];
  onChange: (candidates: Candidate[]) => void;
  onApply: (candidates: Candidate[]) => void;
  pending: boolean;
}) {
  const [entry, setEntry] = useState<Candidate>(emptyCandidate);
  const [paste, setPaste] = useState("");
  const [error, setError] = useState("");
  const [bulk, setBulk] = useState(false);
  const [catalog, setCatalog] = useState("");
  const set = <K extends keyof Candidate>(key: K, value: Candidate[K]) =>
    setEntry((previous) => ({ ...previous, [key]: value }));
  function put(items: Candidate[]) {
    const next = new Map(candidates.map((item) => [item.sku, item]));
    for (const item of items) next.set(item.sku, item);
    if (next.size > 250) {
      setError("Inclua até 250 itens por simulação.");
      return false;
    }
    onChange(Array.from(next.values()));
    setError("");
    return true;
  }
  function importList() {
    const rows = paste.split(/\r?\n/).filter((line) => line.trim());
    const items: Candidate[] = [];
    for (const [index, line] of rows.entries()) {
      const [
        sku,
        compare_sku,
        name,
        model,
        rawCost,
        rawPrice,
        rawMaximum,
        ...rest
      ] = line
        .split(line.includes("\t") ? "\t" : ";")
        .map((part) => part.trim());
      const cost = rawCost ? Number(rawCost.replace(",", ".")) : null;
      const price = rawPrice ? Number(rawPrice.replace(",", ".")) : null;
      const maximum = rawMaximum ? Number(rawMaximum) : undefined;
      if (
        !sku ||
        rest.length ||
        [sku, compare_sku, name, model].some(
          (value) => value && value.length > 120,
        ) ||
        [cost, price].some(
          (value) =>
            value !== null &&
            (!Number.isFinite(value) || value < 0 || value > 1_000_000_000),
        ) ||
        (maximum !== undefined &&
          (!Number.isInteger(maximum) || maximum < 0 || maximum > 1_000_000))
      ) {
        setError(
          `Confira o código, os valores e o limite na linha ${index + 1}.`,
        );
        return;
      }
      items.push({
        sku,
        compare_sku: compare_sku || null,
        name: name || null,
        model: model || null,
        cost,
        price,
        maximum,
      });
    }
    if (items.length && put(items)) {
      setPaste("");
      setBulk(false);
    }
  }
  const suggestions = plan?.selection.suggestions ?? [];
  return (
    <DataPanel
      title="Produtos candidatos"
      span="full"
      help={
        <p>
          Use o SKU interno do catálogo ou informe um item de lista com
          descrição e um SKU comparável vendido na mesma grade. Para preço e
          custo de fornecedores, informe os valores cotados. O limite é a
          quantidade máxima disponível para compra.
        </p>
      }
    >
      <div className={s.stack}>
        {suggestions.length > 0 && (
          <div className={s.actions}>
            <Select
              label="Candidatos da coleção no catálogo"
              value={catalog}
              onValueChange={setCatalog}
              placeholder="Selecionar SKU"
              options={suggestions.map((item) => ({
                value: item.sku,
                label: `${item.sku} · ${item.name} · ${gradeLabel(item.grade)}`,
              }))}
            />
            <Button
              type="button"
              variant="secondary"
              disabled={!catalog}
              onClick={() => {
                if (catalog)
                  setEntry(
                    candidates.find((item) => item.sku === catalog) ?? {
                      ...emptyCandidate,
                      sku: catalog,
                    },
                  );
                setCatalog("");
              }}
            >
              Carregar SKU
            </Button>
            {plan && plan.selection.suggestion_count > suggestions.length && (
              <span>
                Primeiros {suggestions.length} SKUs. Também é possível digitar o
                código.
              </span>
            )}
          </div>
        )}
        <form
          className={s.stack}
          onSubmit={(event) => {
            event.preventDefault();
            const sku = entry.sku.trim();
            if (
              sku &&
              put([
                {
                  ...entry,
                  sku,
                  name: entry.name?.trim() || null,
                  model: entry.model?.trim() || null,
                  compare_sku: entry.compare_sku?.trim() || null,
                },
              ])
            )
              setEntry(emptyCandidate);
          }}
        >
          <div className={s.fields}>
            <Input
              label="SKU candidato"
              required
              value={entry.sku}
              maxLength={120}
              onChange={(e) => set("sku", e.target.value)}
            />
            <Input
              label="SKU comparável"
              value={entry.compare_sku ?? ""}
              maxLength={120}
              onChange={(e) => set("compare_sku", e.target.value)}
            />
            <Input
              label="Descrição do item de lista"
              value={entry.name ?? ""}
              maxLength={120}
              onChange={(e) => set("name", e.target.value)}
            />
            <Input
              label="Modelo do item de lista"
              value={entry.model ?? ""}
              maxLength={120}
              onChange={(e) => set("model", e.target.value)}
            />
            <NumberField
              label="Custo cotado (R$)"
              value={entry.cost ?? null}
              max={1_000_000_000}
              onChange={(value) => set("cost", value)}
            />
            <NumberField
              label="Preço bruto cotado (R$)"
              value={entry.price ?? null}
              max={1_000_000_000}
              onChange={(value) => set("price", value)}
            />
            <NumberField
              label="Limite de unidades"
              value={entry.maximum ?? null}
              max={1_000_000}
              step={1}
              onChange={(value) => set("maximum", value ?? undefined)}
            />
          </div>
          <div className={s.actions}>
            <Button type="submit" variant="secondary">
              Incluir produto
            </Button>
            <Button
              type="button"
              variant="ghost"
              onClick={() => setBulk(!bulk)}
              aria-expanded={bulk}
            >
              Colar lista
            </Button>
          </div>
        </form>
        {bulk && (
          <div className={s.stack}>
            <Textarea
              label="Lista de produtos"
              value={paste}
              rows={5}
              onChange={(event) => setPaste(event.target.value)}
              description="Sem cabeçalho, uma linha por item. Separe por tabulação ou ponto e vírgula na ordem SKU, comparável, descrição, modelo, custo, preço, limite."
            />
            <div className={s.actions}>
              <Button type="button" variant="secondary" onClick={importList}>
                Incluir lista
              </Button>
            </div>
          </div>
        )}
        {error && (
          <Alert title="Revise a lista de produtos" tone="danger">
            {error}
          </Alert>
        )}
        {candidates.length > 0 ? (
          <div className={s.stack}>
            <SortableDataTable
              rowKey="sku"
              rows={candidates}
              minWidth={510}
              columns={[
                { key: "sku", label: "SKU" },
                {
                  key: "compare_sku",
                  label: "Comparável",
                  render: (_, row) => row.compare_sku || "—",
                },
                {
                  key: "cost",
                  label: "Custo cotado",
                  render: (_, row) => brl(row.cost ?? null),
                },
                {
                  key: "actions",
                  label: "Ações",
                  render: (_, row) => (
                    <span className={s.actions}>
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        onClick={() => setEntry(row)}
                      >
                        Editar {row.sku}
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        variant="ghost"
                        onClick={() =>
                          onChange(
                            candidates.filter((item) => item.sku !== row.sku),
                          )
                        }
                      >
                        Remover {row.sku}
                      </Button>
                    </span>
                  ),
                },
              ]}
            />
            <div className={s.actions}>
              <Button
                type="button"
                disabled={pending}
                onClick={() => onApply(candidates)}
              >
                {pending ? "Calculando…" : "Distribuir unidades"}
              </Button>
            </div>
          </div>
        ) : (
          <EmptyState
            icon={<PackageSearch />}
            title="Nenhum candidato"
            description="Inclua SKUs do catálogo ou da lista de compra."
          />
        )}
      </div>
    </DataPanel>
  );
}

export function DraftList({
  drafts,
  onOpen,
}: {
  drafts: DraftSummary[];
  onOpen: (key: string) => void;
}) {
  return (
    <DataPanel title="Rascunhos da loja" span="full">
      {drafts.length ? (
        <SortableDataTable
          rowKey="key"
          rows={drafts}
          minWidth={630}
          columns={[
            {
              key: "title",
              label: "Pedido",
              render: (_, row) => (
                <Button variant="ghost" onClick={() => onOpen(row.key)}>
                  {row.title}
                </Button>
              ),
            },
            { key: "season", label: "Coleção" },
            {
              key: "as_of",
              label: "Data-base",
              render: (_, row) => day(row.as_of),
            },
            { key: "units", label: "Unidades" },
            {
              key: "known_cost",
              label: "Custo conhecido",
              render: (_, row) => brl(row.known_cost),
            },
          ]}
        />
      ) : (
        <EmptyState
          title="Nenhum rascunho salvo"
          icon={<ClipboardList />}
          description="Os pedidos salvos desta loja aparecem aqui."
        />
      )}
    </DataPanel>
  );
}
