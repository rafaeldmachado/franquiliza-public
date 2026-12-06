"use client";

import { useEffect, useRef, useState } from "react";
import { CalendarCheck, ContactRound } from "lucide-react";
import { Temporal } from "@js-temporal/polyfill";
import { Alert } from "@/components/arc/alert/alert";
import { Badge } from "@/components/arc/badge/badge";
import { Button } from "@/components/arc/button/button";
import { Dialog, DialogContent } from "@/components/arc/dialog/dialog";
import { Input } from "@/components/arc/input/input";
import { Select } from "@/components/arc/select/select";
import { SearchField } from "@/components/arc/search-field/search-field";
import { Skeleton } from "@/components/arc/skeleton/skeleton";
import {
  SortableDataTable,
  type DataColumn,
  type SortState,
} from "@/components/arc/sortable-data-table/sortable-data-table";
import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@/components/arc/tabs/tabs";
import {
  AnalysisGrid,
  Breakdown,
  ContextHelp,
  DataPanel,
  FilterBar,
  FilterSelect,
} from "@/components/system/blocks";
import {
  DateRangeFilter,
  type SavedDateRange,
  useSavedDateRange,
} from "@/components/system/date-range-filter";
import { NothingHere } from "@/components/workspace/ui";
import type { Store } from "@/components/workspace/types";
import { useMutation, useResource } from "@/hooks/use-resource";
import { CustomerProfile } from "./customer-profile";
import { CrmInbox } from "./crm-inbox";
import { CrmSettings } from "./crm-settings";
import {
  type Channel,
  type Configuration,
  type Customer,
  type CustomerMap,
  formatDate,
  money,
  segmentNames,
} from "./crm-types";
import s from "./crm.module.css";

const teamOptions = (team: Record<string, string>) => [
  { value: "all", label: "Toda a equipe" },
  ...Object.entries(team).map(([value, label]) => ({ value, label })),
];
type OpenProfile = (id: string, range?: SavedDateRange) => void;

function CustomerPortfolio({
  base,
  store,
  config,
  onProfile,
  refreshKey,
}: {
  base: string;
  store: Store;
  config: Configuration;
  onProfile: OpenProfile;
  refreshKey: number;
}) {
  const clock = new Intl.DateTimeFormat("en-CA", {
    timeZone: config.timezone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date());
  const [range, setRange, rangeReady] = useSavedDateRange(
    `${config.subject}:${store.tenant_id}:${store.id}:crm`,
    clock,
    "last_3_months",
  );
  const [search, setSearch] = useState("");
  const [submittedSearch, setSubmittedSearch] = useState("");
  const [segment, setSegment] = useState("all");
  const [assignee, setAssignee] = useState("all");
  const [offset, setOffset] = useState(0);
  const [pageOnly, setPageOnly] = useState("");
  const [sort, setSort] = useState<SortState>({
    key: "last_purchase",
    direction: "desc",
  });
  useEffect(() => {
    const timer = setTimeout(() => {
      setSubmittedSearch(search.trim());
      setOffset(0);
      setPageOnly("");
    }, 250);
    return () => clearTimeout(timer);
  }, [search]);
  const filters = new URLSearchParams({
    start: range.start,
    end: range.end,
    search: submittedSearch,
    segment,
    assignee: assignee === "all" ? "" : assignee,
  }).toString();
  const [savedSummary, setSavedSummary] = useState<{
    filters: string;
    data: CustomerMap;
  }>();
  const includeSummary = pageOnly !== filters;
  const result = useResource<CustomerMap>(
    rangeReady
      ? `${base}/customers?${filters}&include_summary=${includeSummary}&offset=${offset}&sort=${sort.key}&direction=${sort.direction}`
      : null,
  );
  const freshSummary = result.data?.total != null ? result.data : undefined;
  const summary =
    freshSummary ??
    (savedSummary?.filters === filters ? savedSummary.data : undefined);
  useEffect(() => {
    if (freshSummary) setSavedSummary({ filters, data: freshSummary });
  }, [filters, freshSummary]);
  const lastRefresh = useRef(refreshKey);
  useEffect(() => {
    if (lastRefresh.current !== refreshKey) {
      lastRefresh.current = refreshKey;
      if (includeSummary) void result.reload();
      else setPageOnly("");
    }
  }, [includeSummary, result.reload, refreshKey]);
  function goTo(next: number) {
    if (summary) setPageOnly(filters);
    setOffset(next);
  }
  const columns: DataColumn<Customer>[] = [
    {
      key: "name",
      label: "Cliente",
      render: (_, row) => (
        <Button
          onClick={() => onProfile(row.id, range)}
          variant="ghost"
          size="sm"
        >
          {row.name}
        </Button>
      ),
    },
    { key: "assignee_name", label: "Responsável" },
    { key: "period_visits", label: "Visitas", numeric: true },
    {
      key: "last_purchase",
      label: "Última compra",
      render: (_, row) => formatDate(row.last_purchase),
    },
    { key: "recency_days", label: "Recência (dias)", numeric: true },
    { key: "interval_days", label: "Intervalo (dias)", numeric: true },
    {
      key: "spend",
      label: "Compras no período",
      numeric: true,
      render: (_, row) => money(row.spend),
    },
  ];
  return (
    <div className={s.flow}>
      <FilterBar>
        <SearchField
          label="Buscar clientes"
          labelHidden
          placeholder="Buscar clientes"
          value={search}
          onValueChange={setSearch}
        />
        {config.manage && (
          <FilterSelect
            label="Responsável"
            value={assignee}
            options={[
              ...teamOptions(config.team),
              { value: "unassigned", label: "Sem responsável" },
            ]}
            onValueChange={(value) => {
              setAssignee(value);
              setOffset(0);
              setPageOnly("");
            }}
          />
        )}
        <FilterSelect
          label="Segmento"
          value={segment}
          options={Object.entries(segmentNames).map(([value, label]) => ({
            value,
            label,
          }))}
          onValueChange={(value) => {
            setSegment(value);
            setOffset(0);
            setPageOnly("");
          }}
        />
        <DateRangeFilter
          value={range}
          onChange={(value) => {
            setRange(value);
            setOffset(0);
            setPageOnly("");
          }}
          clock={clock}
        />
      </FilterBar>
      {result.error && (
        <Alert tone="danger" title={result.error}>
          <Button
            variant="secondary"
            onClick={() => {
              void result.reload();
            }}
          >
            Tentar novamente
          </Button>
        </Alert>
      )}
      {!result.data && !summary && !result.error && (
        <Skeleton lines={5} label="Carregando mapa de clientes" />
      )}
      <AnalysisGrid inset={false}>
        {summary && (
          <DataPanel
            title="Recorrência da carteira"
            span="full"
            detail={`${summary.total} clientes`}
            help={
              <ContextHelp
                label="Como a recorrência é calculada"
                summary="Dias distintos de compra até a data final"
              >
                A carteira usa o cliente registrado no ERP. Visitas são dias
                distintos com compras válidas. Compras anônimas e canceladas
                ficam de fora.
                {summary.synced_at &&
                  ` Última sincronização registrada em ${formatDate(summary.synced_at)}.`}
              </ContextHelp>
            }
          >
            {summary.chart.length ? (
              <Breakdown
                rows={summary.chart.map(({ segment, customers }) => ({
                  label: segmentNames[segment] || segment,
                  value: customers,
                  formatted: String(customers),
                }))}
                valueLabel="Clientes"
              />
            ) : (
              <NothingHere
                icon={<ContactRound />}
                title="Nenhum cliente neste filtro"
                description={
                  summary.source
                    ? "Ajuste os filtros da carteira."
                    : "Vincule uma origem ERP para consultar compras identificadas."
                }
              />
            )}
          </DataPanel>
        )}
        {result.data?.items.length || summary?.total || offset > 0 ? (
          <DataPanel
            title="Clientes"
            span="full"
            detail={`${formatDate(range.start)} a ${formatDate(range.end)} · BRL`}
          >
            <SortableDataTable
              columns={columns}
              rows={result.data?.items ?? []}
              emptyMessage={
                result.loading
                  ? "Carregando clientes…"
                  : "Nenhum cliente nesta página"
              }
              rowKey="id"
              serverSort={sort}
              onSortChange={(value) => {
                setSort(value);
                goTo(0);
              }}
              minWidth={820}
              caption="Carteira de clientes"
            />
            {(offset > 0 || result.data?.more) && (
              <div className={s.controls}>
                <Button
                  variant="secondary"
                  disabled={!offset}
                  onClick={() => goTo(Math.max(0, offset - 50))}
                >
                  Anterior
                </Button>
                <Button
                  variant="secondary"
                  disabled={!result.data?.more}
                  onClick={() => goTo(offset + 50)}
                >
                  Próxima
                </Button>
              </div>
            )}
          </DataPanel>
        ) : null}
      </AnalysisGrid>
    </div>
  );
}

type PlanItem = {
  id: string;
  name: string;
  assignee_name: string;
  reason: string;
  due: string;
  conversation_id: string | null;
  day?: string;
  block: string | null;
  scheduled: boolean;
  resolved_customer?: boolean;
};
type Capacity = {
  daily: number;
  weekly: number;
  observed: number;
  working_days: number;
  completed_today: number;
  completed_week: number;
  available: Record<string, number>;
};
type Plan = {
  today: string;
  through: string;
  items: PlanItem[];
  overflow: PlanItem[];
  more: boolean;
  capacities: Record<string, Capacity>;
  quiet: boolean;
};
const outcomes = [
  { value: "resolved", label: "Solicitação resolvida" },
  { value: "contacted", label: "Contato registrado" },
  { value: "not_now", label: "Sem interesse agora" },
  { value: "opt_out", label: "Não deseja receber promoções" },
];

function ActionPlan({
  base,
  config,
  onProfile,
  onConversation,
}: {
  base: string;
  config: Configuration;
  onProfile: OpenProfile;
  onConversation: (id: string) => void;
}) {
  const [view, setView] = useState("day");
  const [assignee, setAssignee] = useState("all");
  const [offset, setOffset] = useState(0);
  const [action, setAction] = useState<{
    item: PlanItem;
    mode: "complete" | "defer" | "schedule";
  } | null>(null);
  const [outcome, setOutcome] = useState("resolved");
  const [due, setDue] = useState("");
  const [timeError, setTimeError] = useState("");
  const query = new URLSearchParams({
    view,
    offset: String(offset),
    assignee: assignee === "all" ? "" : assignee,
  });
  const result = useResource<Plan>(`${base}/plan?${query}`);
  const mutation = useMutation(result.reload);
  function begin(item: PlanItem, mode: "complete" | "defer" | "schedule") {
    mutation.clear();
    setTimeError("");
    setDue("");
    setOutcome("resolved");
    setAction({ item, mode });
  }
  async function submit() {
    if (!action) return;
    let at: string | undefined;
    if (action.mode !== "complete") {
      try {
        at = Temporal.PlainDateTime.from(due)
          .toZonedDateTime(config.timezone, { disambiguation: "reject" })
          .toInstant()
          .toString();
      } catch {
        setTimeError("Informe a data e o horário da loja.");
        return;
      }
    }
    const saved = await mutation.execute(`${base}/plan/${action.item.id}`, {
      mode: action.mode,
      ...(at ? { at } : { outcome }),
    });
    if (saved) setAction(null);
  }
  const renderItems = (items: PlanItem[]) => (
    <ul className={s.list}>
      {items.map((item) => (
        <li key={item.id}>
          <div className={s.toolbar}>
            <strong>{item.name}</strong>
            <span className={s.muted}>
              {item.day ? formatDate(item.day) : formatDate(item.due)} ·{" "}
              {item.assignee_name}
            </span>
          </div>
          <span>{item.reason}</span>
          {item.block && <span className={s.muted}>{item.block}</span>}
          <div className={s.controls}>
            {item.resolved_customer && (
              <Button
                variant="secondary"
                size="sm"
                onClick={() => onProfile(item.id)}
              >
                Ver cliente
              </Button>
            )}
            {item.conversation_id && (
              <Button
                variant="secondary"
                size="sm"
                onClick={() => onConversation(item.conversation_id!)}
              >
                Abrir conversa
              </Button>
            )}
            <Button
              variant="ghost"
              size="sm"
              onClick={() => begin(item, "complete")}
            >
              Registrar resultado
            </Button>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => begin(item, "defer")}
            >
              Adiar
            </Button>
            {item.resolved_customer && (
              <Button
                variant="ghost"
                size="sm"
                onClick={() => begin(item, "schedule")}
              >
                Agendar retorno
              </Button>
            )}
          </div>
        </li>
      ))}
    </ul>
  );
  return (
    <div className={s.flow}>
      <FilterBar>
        {config.manage && (
          <FilterSelect
            label="Responsável"
            value={assignee}
            options={teamOptions(config.team)}
            onValueChange={(value) => {
              setAssignee(value);
              setOffset(0);
            }}
          />
        )}
        <FilterSelect
          label="Período do plano"
          value={view}
          options={[
            { value: "day", label: "Hoje" },
            { value: "week", label: "Esta semana" },
          ]}
          onValueChange={(value) => {
            setView(value);
            setOffset(0);
          }}
        />
        <Button
          variant="secondary"
          loading={result.loading}
          onClick={() => void result.reload()}
        >
          Atualizar plano
        </Button>
      </FilterBar>
      {result.error && <Alert tone="danger" title={result.error} />}
      {!result.data && !result.error && (
        <Skeleton label="Carregando plano" lines={4} />
      )}
      {result.data && (
        <div className={s.flow}>
          <DataPanel
            title="Capacidade de atendimento"
            detail={`${formatDate(result.data.today)} a ${formatDate(result.data.through)}`}
            help={
              <ContextHelp
                label="Cálculo da capacidade"
                summary="Conclusões por dia de trabalho nos últimos 28 dias"
              >
                Quando há pouco histórico, vale a capacidade inicial da loja. Os
                limites da equipe e os retornos já concluídos reduzem as vagas
                disponíveis.
              </ContextHelp>
            }
          >
            <ul className={s.list}>
              {Object.entries(result.data.capacities).map(([id, item]) => (
                <li key={id}>
                  <strong>{config.team[id] || "Minha carteira"}</strong>
                  <span>
                    {item.completed_today}/{item.daily} concluídos hoje ·{" "}
                    {item.completed_week}/{item.weekly} na semana
                  </span>
                  <span className={s.muted}>
                    {item.observed} conclusões em {item.working_days} dias de
                    trabalho anteriores
                  </span>
                </li>
              ))}
            </ul>
          </DataPanel>
          <DataPanel
            title={view === "day" ? "Ações de hoje" : "Ações da semana"}
            detail={
              result.data.quiet ? "Fora do horário promocional" : undefined
            }
          >
            {result.data.items.length ? (
              renderItems(result.data.items)
            ) : (
              <NothingHere
                icon={<CalendarCheck />}
                title="Sem ações nesta fila"
                description="Mensagens e retornos pendentes aparecem conforme a capacidade da carteira."
              />
            )}
          </DataPanel>
          {result.data.overflow.length > 0 && (
            <DataPanel
              title="Retornos e mensagens sem vaga"
              detail="Confira os compromissos e reagende se necessário."
            >
              {renderItems(result.data.overflow)}
            </DataPanel>
          )}
          {(offset > 0 || result.data.more) && (
            <div className={s.controls}>
              <Button
                variant="secondary"
                disabled={!offset}
                onClick={() => setOffset(Math.max(0, offset - 40))}
              >
                Página anterior
              </Button>
              <Button
                variant="secondary"
                disabled={!result.data.more}
                onClick={() => setOffset(offset + 40)}
              >
                Próxima página
              </Button>
            </div>
          )}
        </div>
      )}
      {action && (
        <Dialog
          open
          onOpenChange={(value) => {
            if (!value) setAction(null);
          }}
        >
          <DialogContent
            title={
              action.mode === "complete"
                ? "Registrar resultado"
                : action.mode === "defer"
                  ? "Adiar ação"
                  : "Agendar retorno"
            }
            description={action.item.name}
          >
            <div className={s.flow}>
              {action.mode === "complete" ? (
                <Select
                  label="Resultado"
                  options={outcomes}
                  value={outcome}
                  onValueChange={setOutcome}
                />
              ) : (
                <Input
                  label="Data e horário da loja"
                  value={due}
                  type="datetime-local"
                  onChange={(event) => setDue(event.target.value)}
                />
              )}
              {(timeError || mutation.error) && (
                <Alert tone="danger" title={timeError || mutation.error} />
              )}
              <Button loading={mutation.pending} onClick={() => void submit()}>
                Salvar
              </Button>
            </div>
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}

export function Crm({ store }: { store: Store; subject: string }) {
  const base = `/stores/${store.id}/crm`;
  const config = useResource<Configuration>(`${base}/configuration`);
  const [tab, setTab] = useState("map");
  const [conversation, setConversation] = useState("");
  const [selection, setSelection] = useState<{
    id: string;
    range?: SavedDateRange;
  } | null>(null);
  const [version, setVersion] = useState(0);
  const trigger = useRef<HTMLElement | null>(null);
  const channels = useResource<Channel[]>(
    tab === "inbox" || selection ? `${base}/channels` : null,
  );
  function onProfile(id: string, range?: SavedDateRange) {
    trigger.current = document.activeElement as HTMLElement | null;
    setSelection({ id, range });
  }
  function openConversation(id: string) {
    setSelection(null);
    setConversation(id);
    setTab("inbox");
  }
  async function refresh() {
    await config.reload();
  }
  if (config.error)
    return (
      <Alert tone="danger" title={config.error}>
        <Button variant="secondary" onClick={() => void config.reload()}>
          Tentar novamente
        </Button>
      </Alert>
    );
  if (!config.data) return <Skeleton lines={5} label="Carregando CRM" />;
  const details = config.data;
  return (
    <Tabs value={tab} onValueChange={setTab} className={s.flow}>
      <TabsList aria-label="Áreas do CRM">
        <TabsTrigger value="map">Mapa de clientes</TabsTrigger>
        <TabsTrigger value="plan">Plano de ação</TabsTrigger>
        <TabsTrigger value="inbox">Comunicações</TabsTrigger>
        {details.manage && (
          <TabsTrigger value="settings">Configuração</TabsTrigger>
        )}
      </TabsList>
      <TabsContent animated={false} value="map">
        <CustomerPortfolio
          refreshKey={version}
          base={base}
          store={store}
          config={details}
          onProfile={onProfile}
        />
      </TabsContent>
      <TabsContent animated={false} value="plan">
        <ActionPlan
          base={base}
          config={details}
          onProfile={onProfile}
          onConversation={openConversation}
        />
      </TabsContent>
      <TabsContent animated={false} value="inbox">
        {channels.error ? (
          <Alert tone="danger" title={channels.error}>
            <Button variant="secondary" onClick={() => void channels.reload()}>
              Tentar novamente
            </Button>
          </Alert>
        ) : !channels.data ? (
          <Skeleton lines={4} label="Carregando canais" />
        ) : !channels.data.some((channel) => channel.available) ? (
          <DataPanel title="Comunicações">
            <Badge tone="neutral">Em breve</Badge>
          </DataPanel>
        ) : (
          <CrmInbox
            base={base}
            config={details}
            conversation={conversation}
            onConversation={setConversation}
            onProfile={onProfile}
            channels={channels.data}
          />
        )}
      </TabsContent>
      {details.manage && (
        <TabsContent animated={false} value="settings">
          <CrmSettings base={base} config={details} refresh={refresh} />
        </TabsContent>
      )}
      {selection && (
        <CustomerProfile
          key={selection.id}
          base={base}
          customerId={selection.id}
          range={selection.range}
          config={details}
          channels={channels.data || []}
          onClose={() => setSelection(null)}
          onConversation={openConversation}
          trigger={trigger.current}
          reload={async () => {
            setVersion((value) => value + 1);
          }}
        />
      )}
    </Tabs>
  );
}
