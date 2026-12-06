"use client";

import { useEffect, useRef, useState } from "react";
import { CalendarRange, ClipboardList } from "lucide-react";
import { Alert } from "@/components/arc/alert/alert";
import { Button } from "@/components/arc/button/button";
import { EmptyState } from "@/components/arc/empty-state/empty-state";
import { Input } from "@/components/arc/input/input";
import { Skeleton } from "@/components/arc/skeleton/skeleton";
import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@/components/arc/tabs/tabs";
import { DataPanel } from "@/components/system/blocks";
import { useResource } from "@/hooks/use-resource";
import { api } from "@/lib/api";
import {
  AssumptionFields,
  ContextFields,
  shortContext,
} from "./seasonal-fields";
import { CandidateIntake, DraftList, RankedTable } from "./seasonal-order";
import { ForecastResults, StockResults } from "./seasonal-results";
import {
  brl,
  defaults,
  fmt,
  type Candidate,
  type Draft,
  type DraftSummary,
  type Plan,
  type Scenario,
  type Source,
} from "./seasonal-types";
import { can, dateValue, type Store } from "./types";
import s from "./seasonal.module.css";

const tabs = [
  ["forecast", "Previsão"],
  ["stock", "Planejamento"],
  ["selection", "Seleção"],
  ["order", "Pedido"],
] as const;

function initialScenario(source: Source): Scenario {
  const [yy, mm] = source.as_of.split("-").map(Number);
  const upcoming = dateValue(new Date(yy, mm, 1));
  return {
    context: {
      connection: source.id,
      as_of: source.as_of,
      season: "",
      comparable_collection: "",
      season_from: upcoming,
      season_to: upcoming,
      comparable_from: dateValue(new Date(yy - 1, mm, 1)),
      aliases: {},
    },
    assumptions: defaults,
    candidates: [],
  };
}

export function Seasonal({ store }: { store: Store }) {
  const path = `/stores/${encodeURIComponent(store.id)}/seasonal`;
  const sources = useResource<{
    sources: Source[];
    families: Record<string, string>;
  }>(`${path}/sources`);
  const drafts = useResource<{ drafts: DraftSummary[] }>(`${path}/drafts`);
  const [scenario, setScenario] = useState<Scenario>();
  const [computed, setComputed] = useState<{ plan: Plan; request: string }>();
  const [saved, setSaved] = useState<Draft>();
  const [editing, setEditing] = useState(true);
  const [tab, setTab] = useState<string>("forecast");
  const [quantities, setQuantities] = useState<Record<string, number>>({});
  const [title, setTitle] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState("");
  const busy = useRef(false);
  const saveKey = useRef<{ body: string; key: string }>(null);
  useEffect(() => {
    if (!scenario && sources.data?.sources.length)
      setScenario(initialScenario(sources.data.sources[0]));
  }, [scenario, sources.data]);

  async function run(action: string, task: () => Promise<void>) {
    if (busy.current) return;
    busy.current = true;
    setError("");
    setPending(action);
    try {
      await task();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Tente novamente.");
    } finally {
      busy.current = false;
      setPending("");
    }
  }

  const plan = saved?.plan ?? computed?.plan;
  const activeSource = sources.data?.sources.find(
    (item) => item.id === scenario?.context.connection,
  );
  const stale = Boolean(
    computed && !saved && computed.request !== JSON.stringify(scenario),
  );
  const mayWrite = can(store, "seasonal:write");
  function calculate(candidates?: Candidate[]) {
    if (!scenario) return;
    const next = candidates ? { ...scenario, candidates } : scenario;
    const body = JSON.stringify(next);
    void run("preview", async () => {
      const plan: Plan = await api(`${path}/preview`, { method: "POST", body });
      setComputed({ plan, request: body });
      setQuantities(
        Object.fromEntries(
          plan.selection.rows.map((row) => [row.sku, row.quantity]),
        ),
      );
      setTitle(
        (previous) => previous || `Compra ${plan.scenario.context.season}`,
      );
      setEditing(false);
    });
  }
  const liveLines =
    computed?.plan.selection.rows.flatMap((row) =>
      quantities[row.sku] > 0
        ? [{ ...row, quantity: quantities[row.sku] }]
        : [],
    ) ?? [];
  const lines = saved?.lines ?? liveLines;
  const units = lines.reduce((total, row) => total + row.quantity, 0);
  const cost =
    lines.reduce(
      (total, row) => total + Math.round((row.cost ?? 0) * 100) * row.quantity,
      0,
    ) / 100;
  const noCost = lines.reduce(
    (total, row) => total + (row.cost === null ? row.quantity : 0),
    0,
  );
  const retail = lines.some((row) => row.price === null)
    ? null
    : lines.reduce((total, row) => total + (row.price ?? 0) * row.quantity, 0);
  const allocatedByGrade = new Map<string, number>();
  for (const row of liveLines) {
    const key = JSON.stringify(row.grade);
    allocatedByGrade.set(key, (allocatedByGrade.get(key) ?? 0) + row.quantity);
  }
  const budget = computed?.plan.scenario.assumptions.budget;
  const remainingByGrade = new Map(
    computed?.plan.grades.map((row) => {
      const key = JSON.stringify(row.grade);
      return [key, row.gap - (allocatedByGrade.get(key) ?? 0)] as const;
    }),
  );
  const invalid =
    Object.values(quantities).some(
      (count) => count < 0 || !Number.isInteger(count),
    ) ||
    liveLines.some((row) => row.quantity > row.maximum) ||
    computed?.plan.grades.some(
      (row) => (allocatedByGrade.get(JSON.stringify(row.grade)) ?? 0) > row.gap,
    ) ||
    (budget != null && (cost > budget || noCost > 0));

  function save() {
    if (!computed || !scenario || stale || invalid || !title.trim() || !units)
      return;
    const request = {
      title: title.trim(),
      scenario,
      quantities,
      fingerprint: computed.plan.fingerprint,
    };
    const body = JSON.stringify(request);
    if (saveKey.current?.body !== body)
      saveKey.current = { body, key: crypto.randomUUID() };
    const key = saveKey.current.key;
    void run("save", async () => {
      const record: Draft = await api(`${path}/drafts`, {
        method: "POST",
        body: JSON.stringify({ ...request, key }),
      });
      setSaved(record);
      void drafts.reload();
    });
  }

  function download() {
    if (!saved) return;
    void run("export", async () => {
      const file: { csv: string; filename: string } = await api(
        `${path}/drafts/${saved.summary.key}/export`,
      );
      const url = URL.createObjectURL(
        new Blob([file.csv], { type: "text/csv;charset=utf-8" }),
      );
      const link = document.createElement("a");
      link.href = url;
      link.download = file.filename;
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
  }

  const context = saved?.plan.scenario.context ?? scenario?.context;
  const showLiveContext =
    !saved && editing && scenario && activeSource && sources.data;
  const waiting = !plan && (
    <EmptyState
      title="Calcule um cenário"
      icon={<CalendarRange />}
      description="Escolha as coleções, os meses de venda e a data-base."
    />
  );
  const editable = !saved && scenario && context;
  const recalculate = () => calculate();

  return (
    <div className={s.stack}>
      {sources.loading && !saved && !scenario && (
        <Skeleton label="Carregando as origens da loja" lines={3} />
      )}
      {sources.error && !saved && (
        <Alert title="Origem da loja indisponível" tone="danger">
          <Button variant="secondary" onClick={sources.reload}>
            Tentar novamente
          </Button>
        </Alert>
      )}
      {sources.data && !sources.data.sources.length && !saved && (
        <Alert title="Loja sem origem de vendas" tone="info">
          Os rascunhos disponíveis continuam na aba Pedido.
        </Alert>
      )}
      {showLiveContext && (
        <ContextFields
          context={scenario.context}
          source={activeSource}
          sources={showLiveContext.sources}
          families={showLiveContext.families}
          path={path}
          onChange={(value) => setScenario({ ...scenario, context: value })}
          onSource={(item) => {
            setScenario(initialScenario(item));
            setComputed(undefined);
            setQuantities({});
            setTitle("");
          }}
          onApply={recalculate}
          pending={pending === "preview"}
        />
      )}
      {plan && (!editing || saved) && (
        <div className={s.context}>
          <span>
            {saved ? <strong>{saved.summary.title} · </strong> : null}
            {plan.store.name} · {shortContext(plan.scenario.context)}
          </span>
          <Button
            type="button"
            variant="secondary"
            onClick={() => {
              if (saved) setSaved(undefined);
              else setEditing(true);
            }}
          >
            {saved ? "Voltar à simulação" : "Editar contexto"}
          </Button>
        </div>
      )}
      {stale && (
        <Alert title="Premissas pendentes" tone="warning">
          Recalcule para aplicar as alterações a todas as abas.
        </Alert>
      )}
      {error && (
        <Alert title="Não foi possível concluir" tone="danger">
          {error}
        </Alert>
      )}
      <Tabs value={tab} onValueChange={setTab} className={s.tabs}>
        <TabsList aria-label="Planejamento de compras">
          {tabs.map(([key, label]) => (
            <TabsTrigger key={key} value={key}>
              {label}
            </TabsTrigger>
          ))}
        </TabsList>
        <TabsContent value="forecast" className={s.pane} animated={false}>
          {editable && (
            <AssumptionFields
              section="forecast"
              context={context}
              value={scenario.assumptions}
              onChange={(assumptions) =>
                setScenario({ ...scenario, assumptions })
              }
              onApply={recalculate}
              pending={pending === "preview"}
            />
          )}
          {plan ? (
            <ForecastResults key={plan.fingerprint} plan={plan} />
          ) : (
            waiting
          )}
        </TabsContent>
        <TabsContent value="stock" className={s.pane} animated={false}>
          {editable && (
            <AssumptionFields
              section="stock"
              context={context}
              value={scenario.assumptions}
              onChange={(assumptions) =>
                setScenario({ ...scenario, assumptions })
              }
              onApply={recalculate}
              pending={pending === "preview"}
            />
          )}
          {plan ? <StockResults plan={plan} /> : waiting}
        </TabsContent>
        <TabsContent value="selection" className={s.pane} animated={false}>
          {plan?.selection.issues.map((issue) => (
            <Alert key={issue.sku} tone="warning" title={issue.sku}>
              {issue.message}
            </Alert>
          ))}
          {plan && (
            <DataPanel
              title="Distribuição por SKU"
              span="full"
              detail={`Meta de ${fmt(plan.inventory.gap)} unid. · ${fmt(units)} alocadas · Custo conhecido ${brl(cost)}${plan.scenario.assumptions.budget === null ? "" : ` de ${brl(plan.scenario.assumptions.budget)}`}`}
            >
              <RankedTable
                rows={saved ? saved.lines : plan.selection.rows}
                amounts={quantities}
                remainingByGrade={saved ? undefined : remainingByGrade}
                onAmount={
                  saved
                    ? undefined
                    : (sku, quantity) =>
                        setQuantities((previous) => ({
                          ...previous,
                          [sku]: quantity,
                        }))
                }
              />
              {invalid && !saved && (
                <Alert title="Alocação acima dos limites" tone="warning">
                  Confira a necessidade por grade, o limite do SKU e o custo
                  dentro do orçamento.
                </Alert>
              )}
            </DataPanel>
          )}
          {editable ? (
            <>
              <CandidateIntake
                plan={plan}
                candidates={scenario.candidates}
                onChange={(candidates) =>
                  setScenario({ ...scenario, candidates })
                }
                onApply={calculate}
                pending={pending === "preview"}
              />
              <AssumptionFields
                section="selection"
                context={context}
                value={scenario.assumptions}
                onChange={(assumptions) =>
                  setScenario({ ...scenario, assumptions })
                }
                onApply={recalculate}
                pending={pending === "preview"}
              />
            </>
          ) : (
            !plan && waiting
          )}
        </TabsContent>
        <TabsContent value="order" className={s.pane} animated={false}>
          {plan && (
            <DataPanel
              title={saved ? "Pedido salvo" : "Revisão do pedido"}
              span="full"
              detail={`${fmt(units)} unid. · ${brl(cost)} em custos conhecidos · ${brl(retail)} de varejo líquido estimado`}
            >
              <div className={s.stack}>
                {noCost > 0 && (
                  <Alert title="Custo parcial" tone="warning">
                    {fmt(noCost)} unidades aguardam cotação.
                  </Alert>
                )}
                {lines.some((row) => row.origin === "quote") && (
                  <Alert title="Itens de lista no pedido" tone="info">
                    Para conferir esses itens pelo SKU, o catálogo da loja
                    precisa conter seus códigos.
                  </Alert>
                )}
                {plan.inventory.gap > units && (
                  <Alert
                    title="Meta de compra parcialmente atendida"
                    tone="info"
                  >
                    {fmt(plan.inventory.gap - units)} unidades seguem sem
                    alocação.
                  </Alert>
                )}
                {invalid && !saved && (
                  <Alert
                    title="Revise as quantidades na seleção"
                    tone="warning"
                  >
                    A alocação excede a grade, o limite do SKU ou o orçamento.
                  </Alert>
                )}
                {lines.length ? (
                  <RankedTable rows={lines} />
                ) : (
                  <EmptyState
                    title="Pedido sem unidades"
                    icon={<ClipboardList />}
                    description="Distribua as quantidades na aba Seleção."
                  />
                )}
                {saved ? (
                  <div className={s.actions}>
                    {sources.data?.sources.some(
                      (source) =>
                        source.id === saved.plan.scenario.context.connection,
                    ) && (
                      <Button
                        type="button"
                        variant="secondary"
                        onClick={() => {
                          setScenario(saved.plan.scenario);
                          setComputed(undefined);
                          setSaved(undefined);
                          setQuantities({});
                          setTitle("");
                          setEditing(true);
                          setTab("forecast");
                        }}
                      >
                        Duplicar cenário
                      </Button>
                    )}
                    <Button
                      type="button"
                      disabled={Boolean(pending)}
                      onClick={download}
                    >
                      Baixar pedido CSV
                    </Button>
                  </div>
                ) : (
                  mayWrite && (
                    <form
                      className={s.actions}
                      onSubmit={(event) => {
                        event.preventDefault();
                        save();
                      }}
                    >
                      <Input
                        label="Nome do rascunho"
                        maxLength={120}
                        required
                        value={title}
                        onChange={(event) => setTitle(event.target.value)}
                      />
                      <Button
                        type="submit"
                        disabled={
                          !units ||
                          Boolean(invalid) ||
                          stale ||
                          Boolean(pending)
                        }
                      >
                        {pending === "save" ? "Salvando…" : "Salvar rascunho"}
                      </Button>
                    </form>
                  )
                )}
              </div>
            </DataPanel>
          )}
          {drafts.error && (
            <Alert title="Rascunhos indisponíveis" tone="danger">
              <Button variant="secondary" onClick={drafts.reload}>
                Tentar novamente
              </Button>
            </Alert>
          )}
          {drafts.loading && !drafts.data ? (
            <Skeleton label="Carregando rascunhos" lines={4} />
          ) : (
            <DraftList
              drafts={drafts.data?.drafts ?? []}
              onOpen={(key) =>
                void run("open", async () => {
                  setSaved(await api(`${path}/drafts/${key}`));
                })
              }
            />
          )}
        </TabsContent>
      </Tabs>
    </div>
  );
}
