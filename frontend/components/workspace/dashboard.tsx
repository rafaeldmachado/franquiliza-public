"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter, usePathname } from "next/navigation";
import { DatabaseZap, ShieldAlert } from "lucide-react";
import {
  DateRangeFilter,
  dateRangeSummary,
  useSavedDateRange,
  validDate,
  type SavedDateRange,
} from "@/components/system/date-range-filter";
import {
  FilterBar,
  FilterSelect,
  ContextHelp,
} from "@/components/system/blocks";
import { KpiTabs } from "@/components/system/kpi-tabs";
import { TitleBarActions } from "@/components/system/title-bar";
import { useMobileLayout } from "@/components/system/use-mobile-layout";
import { Button } from "@/components/arc/button/button";
import { SearchField } from "@/components/arc/search-field/search-field";
import { Badge } from "@/components/arc/badge/badge";
import { Alert } from "@/components/arc/alert/alert";
import { useResource, useMutation } from "@/hooks/use-resource";
import { LoadState, NothingHere, SaveState } from "./ui";
import { BiMetrics, BiCharts, BiTables } from "./bi-panels";
import { BankBalances } from "./bank-balances";
import { SalesDashboard } from "./sales-dashboard";
import { QueueIndicators, useQueueMetrics } from "./queue-indicators";
import {
  CustomerDashboard,
  CustomerNavigation,
  CustomerFilterFields,
  type CustomerFilters,
} from "./customer-dashboard";
import {
  dashboardTabs,
  dashboardTab,
  defaultDashboardTopic,
  DashboardMeasure,
} from "./dashboard-kpis";
import type { BiCatalog, BiReport } from "./bi-types";
import { type Store, formatDate, can } from "./types";
import s from "./retail-bi.module.css";

const errorMessage = "Verifique a conexão e tente novamente.";
const baseCustomers: CustomerFilters = {
  view: "queue",
  channel: "whatsapp",
  seller: "",
  cooldown: "30",
  pause: "14",
  revisions: false,
};

function businessDate(timezone: string, date = new Date()) {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: timezone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(date);
  return ["year", "month", "day"]
    .map((name) => parts.find((part) => part.type === name)?.value)
    .join("-");
}

type DashboardLocation = { topic: string; params: URLSearchParams };
function readLocation(): DashboardLocation {
  const params = new URLSearchParams(window.location.search);
  const match = /^\/gestao\/([^/]+)$/.exec(window.location.pathname);
  return { topic: match?.[1] || params.get("topic") || "", params };
}

function validRange(start: unknown, end: unknown) {
  return (
    validDate(start) &&
    validDate(end) &&
    start <= end &&
    (Date.parse(end) - Date.parse(start)) / 86400000 <= 366
  );
}

function DashboardSearch({
  customer,
  value,
  onSearch,
}: {
  customer: boolean;
  value: string;
  onSearch: (value: string) => void;
}) {
  const [draft, setDraft] = useState(value);
  return (
    <form
      className={s.searchForm}
      onSubmit={(event) => {
        event.preventDefault();
        onSearch(draft.trim());
      }}
    >
      <SearchField
        label={customer ? "Buscar cliente" : "Buscar nos detalhes"}
        labelHidden
        placeholder={
          customer
            ? "Nome, documento, email ou telefone"
            : "Pedido, produto ou nome"
        }
        value={draft}
        onValueChange={setDraft}
        maxLength={100}
      />
      <Button type="submit" variant="secondary">
        Buscar
      </Button>
    </form>
  );
}

export function Dashboard({
  store,
  subject,
}: {
  store: Store;
  subject: string;
}) {
  const router = useRouter();
  const pathname = usePathname();
  const catalog = useResource<BiCatalog>(`/stores/${store.id}/bi/catalog`);
  const saveSource = useMutation(catalog.reload);
  const [locationState, setLocation] = useState<DashboardLocation | null>(null);
  const [mobileDetail, setMobileDetail] = useState(false);
  const [offset, setOffset] = useState(0);
  const [rangeError, setRangeError] = useState(false);
  const mobile = useMobileLayout();
  const previousLocation = useRef("");
  const topicQueries = useRef(new Map<string, URLSearchParams>());

  useEffect(() => {
    const restore = () => {
      if (previousLocation.current === window.location.href) return;
      previousLocation.current = window.location.href;
      const next = readLocation();
      setLocation(next);
      setMobileDetail(Boolean(next.topic));
      setOffset(0);
      setRangeError(false);
    };
    restore();
    window.addEventListener("popstate", restore);
    return () => window.removeEventListener("popstate", restore);
  }, [pathname]);

  const topics = catalog.data?.topics ?? [];
  const defaultTopic = defaultDashboardTopic(topics);
  const topic = locationState?.topic || defaultTopic;
  const filters = locationState?.params ?? new URLSearchParams();
  const current = topics.find((entry) => entry.id === topic);
  const selectedSource =
    catalog.data?.sources.find((entry) => entry.id === filters.get("source")) ??
    catalog.data?.sources.find(
      (entry) => entry.id === catalog.data?.primary_source,
    ) ??
    (catalog.data?.sources.length === 1 ? catalog.data.sources[0] : undefined);
  const effectiveSource = selectedSource?.id ?? "";
  const fixture = selectedSource?.fixture;
  const clock =
    topic === "inventory" && fixture?.inventory_observed_at
      ? fixture.inventory_observed_at.slice(0, 10)
      : businessDate(
          store.timezone,
          fixture ? new Date(fixture.as_of) : undefined,
        );
  const [savedRange, saveRange, rangeReady] = useSavedDateRange(
    JSON.stringify([subject, store.tenant_id, store.id, topic]),
    clock,
    topic === "cash" ? "next_7_days" : "this_month",
    topic === "cash" ? undefined : fixture?.start,
    topic === "cash"
      ? undefined
      : topic === "inventory"
        ? (fixture?.inventory_observed_at?.slice(0, 10) ?? fixture?.end)
        : fixture?.end,
  );
  const overrideStart = filters.get("start"),
    overrideEnd = filters.get("end");
  const explicitRange = {
    start: validDate(overrideStart) ? overrideStart : savedRange.start,
    end: validDate(overrideEnd) ? overrideEnd : savedRange.end,
  };
  const range =
    (validDate(overrideStart) || validDate(overrideEnd)) &&
    validRange(explicitRange.start, explicitRange.end)
      ? explicitRange
      : validRange(savedRange.start, savedRange.end)
        ? savedRange
        : { start: clock.slice(0, 8) + "01", end: clock };
  const { start, end } = range;
  const portfolio =
    topic === "overview" &&
    filters.get("scope") === "portfolio" &&
    Boolean(catalog.data?.capabilities.portfolio);
  const needsSource = Boolean(
    !portfolio &&
    catalog.data &&
    catalog.data.sources.length > 1 &&
    !effectiveSource,
  );
  const detailOpen = !mobile || mobileDetail;
  const showQueueMetrics =
    topic === "customers" &&
    Boolean(current) &&
    detailOpen &&
    can(store, "queue:write", true);
  const queueMetrics = useQueueMetrics(
    store.id,
    showQueueMetrics && rangeReady ? range : null,
  );

  const headline = useResource<BiReport>(
    locationState && effectiveSource
      ? `/stores/${store.id}/bi/headlines?${new URLSearchParams({ connection_id: effectiveSource })}`
      : null,
    180000,
  );
  const cards = dashboardTabs(topics, headline.data);
  const activeTab = dashboardTab(topic, cards, defaultTopic);
  const search = (filters.get("search") || "").slice(0, 100);
  const facet = (filters.get("facet") || "").slice(0, 100);
  const unit = (filters.get("unit") || "").slice(0, 50);
  const requestedHorizon = filters.get("horizon") || "30";
  const horizon = ["7", "30", "60", "90"].includes(requestedHorizon)
    ? requestedHorizon
    : "30";
  const requestedView = filters.get("customer_view") || baseCustomers.view;
  const requestedChannel =
    filters.get("customer_channel") || baseCustomers.channel;
  const requestedCooldown = filters.get("cooldown") || baseCustomers.cooldown;
  const requestedPause = filters.get("contact_pause") || baseCustomers.pause;
  const customers: CustomerFilters = {
    view: [
      "queue",
      "agenda",
      "all",
      "results",
      ...(catalog.data?.capabilities.customer_identity ? ["history"] : []),
    ].includes(requestedView)
      ? requestedView
      : baseCustomers.view,
    channel: ["all", "whatsapp", "email", "phone"].includes(requestedChannel)
      ? requestedChannel
      : baseCustomers.channel,
    seller: (filters.get("customer_seller") || "").slice(0, 200),
    cooldown:
      /^\d{1,3}$/.test(requestedCooldown) && Number(requestedCooldown) <= 180
        ? requestedCooldown
        : baseCustomers.cooldown,
    pause:
      /^\d{1,3}$/.test(requestedPause) &&
      Number(requestedPause) > 0 &&
      Number(requestedPause) <= 180
        ? requestedPause
        : baseCustomers.pause,
    revisions: filters.get("include_revisions") === "true",
  };
  const params = new URLSearchParams({
    start,
    end,
    search,
    facet,
    unit,
    horizon,
    offset: String(offset),
    limit: "50",
  });
  if (effectiveSource) params.set("connection_id", effectiveSource);
  if (topic === "customers") {
    params.set("customer_view", customers.view);
    params.set("customer_channel", customers.channel);
    params.set("customer_seller", customers.seller);
    params.set("cooldown", customers.cooldown);
    params.set("contact_pause", customers.pause);
    params.set("include_revisions", String(customers.revisions));
  }
  const resource = useResource<BiReport>(
    locationState &&
      rangeReady &&
      detailOpen &&
      current &&
      !needsSource &&
      (effectiveSource || portfolio)
      ? `/stores/${store.id}/bi/${portfolio ? "portfolio" : topic}?${params}`
      : null,
    180000,
  );
  const data = resource.data;
  const detailData = data?.meta.topic === topic || portfolio ? data : undefined;

  function updateLocation(next: string, query: URLSearchParams, push = false) {
    query.set("store_id", store.id);
    query.delete("topic");
    const url = `/gestao${next ? "/" + next : ""}?${query}`;
    if (push) window.history.pushState(null, "", url);
    else window.history.replaceState(null, "", url);
    previousLocation.current = window.location.href;
    setLocation({ topic: next, params: query });
    setOffset(0);
  }

  function remember(values: Record<string, string>) {
    const next = new URLSearchParams(filters);
    for (const [key, value] of Object.entries(values)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    updateLocation(locationState?.topic || "", next);
  }

  function selectTopic(next: string) {
    if (next === topic && locationState?.topic) return;
    topicQueries.current.set(topic, new URLSearchParams(filters));
    const query = new URLSearchParams(topicQueries.current.get(next));
    if (effectiveSource) query.set("source", effectiveSource);
    else query.delete("source");
    setRangeError(false);
    updateLocation(next, query, true);
  }

  function updateRange(next: SavedDateRange) {
    if (!validRange(next.start, next.end)) {
      setRangeError(true);
      return;
    }
    setRangeError(false);
    saveRange(next);
    remember({ start: next.start, end: next.end });
  }

  function updateCustomers(change: Partial<CustomerFilters>) {
    const value = { ...customers, ...change };
    remember({
      customer_view: value.view,
      customer_channel: value.channel,
      customer_seller: value.seller,
      cooldown: value.cooldown,
      contact_pause: value.pause,
      include_revisions: value.revisions ? "true" : "",
    });
  }

  const searchControls = (
    <DashboardSearch
      key={`${topic}:${search}`}
      customer={topic === "customers"}
      value={search}
      onSearch={(value) => remember({ search: value })}
    />
  );
  const dimensions = detailData?.dimensions;
  const units = detailData?.units;
  const hasSource = effectiveSource || portfolio;

  const paneFilters = (
    <FilterBar>
      {topics.length > 1 && (
        <FilterSelect
          label="Visão do dashboard"
          value={topic}
          onValueChange={selectTopic}
          options={topics.map((item) => ({
            value: item.id,
            label: item.label,
          }))}
        />
      )}
      {topic === "overview" && catalog.data?.capabilities.portfolio && (
        <FilterSelect
          label="Lojas"
          value={portfolio ? "portfolio" : "store"}
          onValueChange={(value) => remember({ scope: value })}
          options={[
            { value: "store", label: store.name },
            { value: "portfolio", label: "Consolidar lojas autorizadas" },
          ]}
        />
      )}
      {(catalog.data?.sources.length ?? 0) > 1 && (
        <FilterSelect
          label="Origem"
          value={effectiveSource}
          placeholder="Selecione uma origem"
          onValueChange={(value) => {
            saveSource.clear();
            remember({ source: value });
          }}
          options={catalog.data!.sources.map((entry) => ({
            value: entry.id,
            label: entry.name,
          }))}
        />
      )}
      {topic === "customers" && (
        <CustomerFilterFields
          filters={customers}
          onChange={updateCustomers}
          data={detailData}
        />
      )}
      {current &&
        hasSource &&
        !["overview", "forecast", "marketing", "sales"].includes(topic) &&
        (topic !== "customers" ||
          catalog.data?.capabilities.customer_identity) &&
        searchControls}
      {topic !== "sales" && dimensions?.length ? (
        <FilterSelect
          label="Agrupar por"
          value={facet || "all"}
          onValueChange={(value) =>
            remember({ facet: value === "all" ? "" : value })
          }
          options={[
            { value: "all", label: "Todas as classificações" },
            ...dimensions.map((dimension) => ({
              value: dimension.id,
              label: dimension.label,
            })),
          ]}
        />
      ) : null}
      {topic === "forecast" && (
        <>
          <FilterSelect
            label="Horizonte"
            value={horizon}
            onValueChange={(value) => remember({ horizon: value })}
            options={[7, 30, 60, 90].map((days) => ({
              value: String(days),
              label: `${days} dias`,
            }))}
          />
          {units?.length ? (
            <FilterSelect
              label="Medida"
              value={
                unit ||
                (catalog.data?.capabilities.store_sales ? "revenue" : "")
              }
              placeholder="Selecione uma unidade"
              onValueChange={(value) =>
                remember({ unit: value === "revenue" ? "" : value })
              }
              options={[
                ...(catalog.data?.capabilities.store_sales
                  ? [{ value: "revenue", label: "Receita" }]
                  : []),
                ...units.map((value) => ({
                  value,
                  label: `Demanda em ${value}`,
                })),
              ]}
            />
          ) : null}
        </>
      )}
      {current && (
        <DateRangeFilter
          value={range}
          onChange={updateRange}
          clock={clock}
          futureDays={topic === "cash" ? 7 : 0}
        />
      )}
      {rangeError && (
        <span role="alert">Selecione um intervalo de até 366 dias.</span>
      )}
    </FilterBar>
  );

  return (
    <>
      <TitleBarActions>
        {fixture && (
          <Badge tone="neutral" size="sm">
            Base real de teste · Grafana
          </Badge>
        )}
        {current && detailOpen && (
          <ContextHelp label={current.label} summary={current.description}>
            <p>{current.description}</p>
            {detailData?.notes.map((note) => (
              <p key={note}>{note}</p>
            ))}
            {fixture && (
              <p>Referência {formatDate(fixture.as_of, store.timezone)}.</p>
            )}
          </ContextHelp>
        )}
      </TitleBarActions>
      <LoadState
        error={catalog.error ? errorMessage : ""}
        loading={!catalog.data && catalog.loading}
        retry={catalog.reload}
      >
        {catalog.data && locationState && (
          <>
            {headline.error && (
              <Alert
                tone="warning"
                title={
                  headline.data
                    ? "Falha ao atualizar os indicadores"
                    : "Indicadores indisponíveis"
                }
              >
                <Button size="sm" variant="secondary" onClick={headline.reload}>
                  Atualizar indicadores
                </Button>
              </Alert>
            )}
            {!detailOpen && headline.data?.meta.stale && !fixture && (
              <Alert tone="warning" title="Carga sem atualização recente">
                {headline.data.meta.source_success_at &&
                  formatDate(
                    headline.data.meta.source_success_at,
                    store.timezone,
                  )}
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={headline.loading}
                  onClick={headline.reload}
                >
                  Atualizar indicadores
                </Button>
              </Alert>
            )}
            <KpiTabs
              items={cards}
              value={activeTab}
              onValueChange={selectTopic}
              filters={paneFilters}
              mobileDetail={mobileDetail}
              onMobileDetailChange={(open) => {
                setMobileDetail(open);
                if (!open) {
                  topicQueries.current.set(topic, new URLSearchParams(filters));
                  const query = new URLSearchParams(
                    effectiveSource ? { source: effectiveSource } : {},
                  );
                  updateLocation("", query);
                }
              }}
              mobileFilterLabel={dateRangeSummary(range, clock)}
            >
              <div className={s.pane}>
                {showQueueMetrics && <QueueIndicators resource={queueMetrics} />}
                {!current ? (
                  <NothingHere
                    icon={<ShieldAlert />}
                    title="Visão fora do seu acesso"
                    description="Escolha um dos indicadores disponíveis."
                  />
                ) : !hasSource ? (
                  <NothingHere
                    icon={<DatabaseZap />}
                    title={
                      needsSource
                        ? "Selecione a origem dos dados"
                        : "Aguardando dados da integração"
                    }
                    action={
                      !needsSource &&
                      can(store, "connections:write") && (
                        <Button
                          variant="secondary"
                          onClick={() =>
                            router.push(
                              `/integracoes?store_id=${encodeURIComponent(store.id)}`,
                            )
                          }
                        >
                          Ver integrações
                        </Button>
                      )
                    }
                  />
                ) : (
                  <>
                    {catalog.data.sources.length > 1 &&
                      effectiveSource &&
                      effectiveSource !== catalog.data.primary_source &&
                      can(store, "connections:write") && (
                        <div className={s.actions}>
                          <Button
                            variant="secondary"
                            size="sm"
                            disabled={saveSource.pending}
                            onClick={() =>
                              void saveSource.execute(
                                `/stores/${store.id}/bi/primary-source`,
                                { connection_id: effectiveSource },
                                "PUT",
                              )
                            }
                          >
                            Usar como origem principal
                          </Button>
                          <SaveState {...saveSource} />
                        </div>
                      )}
                    {detailData?.meta.stale && !fixture && (
                      <Alert
                        tone="warning"
                        title="Carga sem atualização recente"
                      >
                        <span>
                          {detailData.meta.source_success_at
                            ? formatDate(
                                detailData.meta.source_success_at,
                                store.timezone,
                              )
                            : "Sem data de carga"}
                        </span>
                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={resource.loading}
                          onClick={resource.reload}
                        >
                          Atualizar
                        </Button>
                      </Alert>
                    )}
                    {detailData?.meta.partial && !fixture && (
                      <Alert
                        tone="warning"
                        title="Cobertura parcial da origem"
                      />
                    )}
                    <LoadState
                      error={resource.error ? errorMessage : ""}
                      loading={!detailData && resource.loading}
                      retry={resource.reload}
                    >
                      {detailData && (
                        <>
                          <DashboardMeasure data={detailData} />
                          {topic === "customers" && (
                            <>
                              <CustomerNavigation
                                filters={customers}
                                onChange={updateCustomers}
                                identity={
                                  catalog.data.capabilities.customer_identity
                                }
                              />
                            </>
                          )}
                          {detailData.layout === "retail-sales" ? (
                            <SalesDashboard
                              data={detailData}
                              offset={offset}
                              loading={resource.loading}
                              onPage={setOffset}
                              searchControls={searchControls}
                              facet={facet}
                              onFacet={(value) => remember({ facet: value })}
                            />
                          ) : detailData.layout === "relationships" ? (
                            <CustomerDashboard
                              data={detailData}
                              catalog={catalog.data}
                              storeId={store.id}
                              offset={offset}
                              loading={resource.loading}
                              onPage={setOffset}
                              reload={resource.reload}
                            />
                          ) : (
                            <>
                              {topic === "cash" && (
                                <BiCharts
                                  items={detailData.charts.filter(
                                    (item) => item.projected,
                                  )}
                                  currency={detailData.meta.currency}
                                  metrics={detailData.metrics}
                                  singleColumn
                                />
                              )}
                              <BiMetrics
                                items={detailData.metrics.filter((item) =>
                                  detailData.layout === "working-capital"
                                    ? item.id.startsWith("trajectory-")
                                    : ![
                                        "stock-health",
                                        "cash-lowest",
                                        "cash-lowest-with-sales",
                                      ].includes(item.id),
                                )}
                                currency={detailData.meta.currency}
                              />
                              <BiCharts
                                items={detailData.charts.filter(
                                  (item) => !item.projected,
                                )}
                                singleColumn={
                                  detailData.layout === "working-capital"
                                }
                                currency={detailData.meta.currency}
                              />
                              <BiTables
                                items={detailData.tables}
                                currency={detailData.meta.currency}
                                offset={offset}
                                loading={resource.loading}
                                onPage={setOffset}
                                start={start}
                                end={end}
                                timezone={detailData.meta.timezone}
                              />
                            </>
                          )}
                        </>
                      )}
                    </LoadState>
                  </>
                )}
                {current && topic === "cash" && <BankBalances store={store} />}
              </div>
            </KpiTabs>
          </>
        )}
      </LoadState>
    </>
  );
}
