"use client";

import { useRef, useState } from "react";
import { ChartNoAxesCombined, MapPin, ShoppingBag } from "lucide-react";
import { Button } from "@/components/arc/button/button";
import { SortableDataTable } from "@/components/arc/sortable-data-table/sortable-data-table";
import { Badge } from "@/components/arc/badge/badge";
import { Dialog, DialogContent } from "@/components/arc/dialog/dialog";
import { AnalysisGrid, Breakdown, DataPanel, FilterBar } from "@/components/system/blocks";
import { calendarDate, DateRangeFilter, type SavedDateRange } from "@/components/system/date-range-filter";
import { useResource } from "@/hooks/use-resource";
import { LoadState, NothingHere } from "./ui";
import s from "./workspace.module.css";

type Count = { label: string; value: number };
type Summary = {
  visits: number;
  opened: number;
  cart: number;
  whatsapp: number;
  whatsapp_cart: number;
  whatsapp_product: number;
  cart_then_whatsapp: number;
  refined: number;
  median_active_ms: number | null;
  median_elapsed_ms: number | null;
  median_detail_ms: number | null;
  median_filter_to_open_ms: number | null;
};
type Report = { today: string; earliest: string } & ({ enabled: false } | {
  enabled: true;
  summary: Summary;
  products: (Count & { kind: string })[];
  filters: { filter: string | null; label: string | null; kind: string; value: number }[];
  geo: { country: string; region: string | null; city: string | null; value: number }[];
  geo_available: boolean;
  geo_coverage: { approximate: number; unknown: number };
});

const integer = new Intl.NumberFormat("pt-BR");
const percent = new Intl.NumberFormat("pt-BR", { style: "percent", maximumFractionDigits: 1 });
const seconds = new Intl.NumberFormat("pt-BR", { style: "unit", unit: "second", maximumFractionDigits: 1 });
const countryNames = new Intl.DisplayNames("pt-BR", { type: "region" });
const sorts: Record<string, string> = {
  default: "Ordem do catálogo", name: "Nome: A–Z", discount: "Maior desconto",
  "best-sellers": "Mais vendidos", newest: "Novidades",
  "price-asc": "Menor preço", "price-desc": "Maior preço",
};

function filterLabel(row: Extract<Report, { enabled: true }>["filters"][number]) {
  if (row.kind === "search_used") return "Busca utilizada";
  if (row.kind === "search_cleared") return "Busca limpa";
  if (row.kind === "sort_changed") return "Ordenação · " + (sorts[row.label ?? ""] ?? "Padrão");
  return [row.filter, row.label ?? "Todos"].filter(Boolean).join(" · ");
}

function Rank({ rows, unit, empty }: { rows: Count[]; unit: string; empty: string }) {
  if (!rows.length) return <p>{empty}</p>;
  return <Breakdown valueLabel={unit} rows={rows.map((row) => ({ ...row, formatted: integer.format(row.value) }))} />;
}

function ReportPanels({ data }: { data: Extract<Report, { enabled: true }> }) {
  const { summary, products, filters, geo, geo_coverage } = data;
  const timing = [
    ["Aba visível por visita", summary.median_active_ms],
    ["Tempo decorrido por visita", summary.median_elapsed_ms],
    ["Detalhe aberto com a aba visível", summary.median_detail_ms],
    ["Do último filtro, busca ou ordem até o detalhe", summary.median_filter_to_open_ms],
  ] as const;
  return (
    <AnalysisGrid inset={false}>
      <DataPanel title="Da visita à consulta" metric={percent.format(summary.whatsapp / summary.visits)}
        detail="das visitas clicaram para consultar pelo WhatsApp"
        help="Cada etapa conta visitas que permitiram análise. É possível consultar um produto diretamente ou enviar uma sacola restaurada. O clique abre o WhatsApp e mede a intenção de consultar.">
        <Rank unit="Visitas" empty="Sem visitas" rows={[
          { label: "Visitas", value: summary.visits },
          { label: "Abriram um detalhe", value: summary.opened },
          { label: "Adicionaram à sacola", value: summary.cart },
          { label: "Clicaram para consultar", value: summary.whatsapp },
          { label: "Adicionaram e depois consultaram pela sacola", value: summary.cart_then_whatsapp },
        ]} />
        <p>{integer.format(summary.whatsapp_cart)} pela sacola · {integer.format(summary.whatsapp_product)} pelo produto</p>
      </DataPanel>
      <DataPanel title="Tempo de navegação" detail="Medianas"
        help="O tempo em aba visível pausa ao ocultar a página. As medianas aparecem com amostras de pelo menos três visitas. O tempo decorrido usa o último registro recebido.">
        <dl>
          {timing.map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{value == null ? "Dados insuficientes" : seconds.format(value / 1_000)}</dd>
            </div>
          ))}
        </dl>
      </DataPanel>
      <DataPanel title="Filtros, busca e ordenação" detail={`${integer.format(summary.refined)} visitas refinaram o catálogo`}
        help="Conta alterações exibidas no catálogo. A busca registra apenas a entrada e a saída do modo de pesquisa.">
        <Rank rows={filters.map((row) => ({ label: filterLabel(row), value: row.value }))}
          unit="Ações" empty="Sem alterações no período" />
      </DataPanel>
      <DataPanel title="Produtos mais clicados" help="Conta visitas que abriram o detalhe ou clicaram para consultar o produto.">
        <Rank rows={products.filter(({ kind }) => kind === "product_open")} unit="Visitas" empty="Sem cliques no período" />
      </DataPanel>
      <DataPanel title="Pausas após rolar" help="Pelo menos metade da área visível do cartão fica na tela por 1,5 segundo após a rolagem parar. É um sinal de exposição.">
        <Rank rows={products.filter(({ kind }) => kind === "product_scroll_pause")} unit="Visitas" empty="Sem pausas no período" />
      </DataPanel>
      <DataPanel title="Visualizações sem rolar" help="Cartões que permanecem visíveis por 1,5 segundo antes de rolar a lista de produtos.">
        <Rank rows={products.filter(({ kind }) => kind === "product_initial_view")} unit="Visitas" empty="Sem visualizações no período" />
      </DataPanel>
      <DataPanel title="Variantes na sacola" help="Conta visitas que adicionaram ou aumentaram a quantidade daquela variante.">
        <Rank rows={products.filter(({ kind }) => kind === "cart_add")} unit="Visitas" empty="Sem adições no período" />
      </DataPanel>
      <DataPanel title="Localização aproximada" action={!data.geo_available ? <Badge tone="neutral">Em breve</Badge> : undefined}
        detail={`${integer.format(geo_coverage.approximate)} estimadas · ${integer.format(geo_coverage.unknown)} desconhecidas`}
        help="A localização é aproximada. Mostramos até dez locais com pelo menos três visitas por local.">
        {data.geo_available && (geo.length ? (
          <Rank rows={geo.map(({ country, region, city, value }) => ({
            label: [city, region, countryNames.of(country)].filter(Boolean).join(" · "), value,
          }))} unit="Visitas" empty="Sem localização" />
        ) : <NothingHere title="Dados insuficientes de localização" icon={<MapPin />} />)}
      </DataPanel>
    </AnalysisGrid>
  );
}

export function StorefrontAnalytics({ endpoint }: { endpoint: string }) {
  const [range, setRange] = useState<SavedDateRange>();
  const params = range ? "?" + new URLSearchParams({ start: range.start, end: range.end }) : "";
  const { data, loading, error, reload } = useResource<Report>(endpoint + params);
  const [clock, setClock] = useState<{ today: string; earliest: string }>();
  if (data && (clock?.today !== data.today || clock.earliest !== data.earliest)) {
    setClock({ today: data.today, earliest: data.earliest });
  }
  const lastWeek = clock && calendarDate(clock.today);
  lastWeek?.setDate(lastWeek.getDate() - 6);
  const defaultStart = lastWeek?.toLocaleDateString("sv-SE");
  return (
    <>
      {clock && defaultStart && (data?.enabled || range) && (
        <FilterBar label="Período da atividade da vitrine">
          <DateRangeFilter value={range ?? { start: defaultStart, end: clock.today }} onChange={setRange}
            clock={clock.today} minDate={clock.earliest} presetKeys={["this_week", "last_week", "this_month"]} />
        </FilterBar>
      )}
      <LoadState loading={loading && !data} error={error} retry={reload}>
        {data && (data.enabled ? data.summary.visits ? (
          <ReportPanels data={data} />
        ) : <NothingHere title="Nenhuma visita no período" icon={<ShoppingBag />} />
          : <NothingHere title="Em breve" icon={<ChartNoAxesCombined />} />)}
      </LoadState>
    </>
  );
}

type MarketingContact = {
  id: string;
  name: string | null;
  phone: string;
  consented_at: string | null;
  unsubscribed_at: string | null;
  likes: number;
};

type Interests = {
  products: { name: string; likes: number; unlikes: number }[];
  contacts: MarketingContact[];
  next_page: number | null;
};

type ContactHistory = {
  products: { id: string; name: string; liked: boolean }[];
  next_page: number | null;
};

function InterestsPages({ page, next, label, onPage }: {
  page: number;
  next: number | null;
  label: string;
  onPage: (page: number) => void;
}) {
  if (page === 1 && next === null) return null;
  return (
    <FilterBar label={label}>
      <Button variant="secondary" disabled={page === 1} onClick={() => onPage(page - 1)}>Anterior</Button>
      <Button variant="secondary" disabled={next === null} onClick={() => { if (next !== null) onPage(next); }}>Próxima</Button>
    </FilterBar>
  );
}

function ContactLikes({ endpoint }: { endpoint: string }) {
  const [page, setPage] = useState(1);
  const { data, loading, error, reload } = useResource<ContactHistory>(endpoint + "?page=" + page);
  return (
    <LoadState loading={loading && !data} error={error} retry={reload}>
      {data && <>
        <SortableDataTable
          rowKey="id" rows={data.products} minWidth={260}
          caption="Histórico de curtidas" emptyMessage="Nenhuma peça curtida."
          columns={[
            { key: "name", label: "Peça", sortable: false },
            { key: "liked", label: "Situação", sortable: false,
              render: (_, row) => <Badge tone={row.liked ? "info" : "neutral"}>{row.liked ? "Curtida" : "Descurtida"}</Badge> },
          ]}
        />
        <InterestsPages page={page} next={data.next_page} label="Páginas do histórico" onPage={setPage} />
      </>}
    </LoadState>
  );
}

export function StorefrontInterests({ endpoint }: { endpoint: string }) {
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<MarketingContact>();
  const contactTrigger = useRef<HTMLButtonElement>(null);
  const products = useResource<Interests>(endpoint);
  const contacts = useResource<Interests>(page === 1 ? null : endpoint + "?page=" + page);
  const current = page === 1 ? products : contacts;
  return (
    <AnalysisGrid inset={false}>
      <DataPanel title="Peças mais curtidas" help="Cada celular conta uma vez por peça. A ordem segue as curtidas ativas. A parte cinza da barra mostra as descurtidas.">
        <LoadState loading={products.loading && !products.data} error={products.error} retry={products.reload}>
          {products.data && (products.data.products.length ? (
            <Breakdown valueLabel="Curtidas e descurtidas"
              rows={products.data.products.map(({ name, likes, unlikes }) => ({
                label: name,
                value: likes + unlikes,
                formatted: `${integer.format(likes)} ${likes === 1 ? "curtida" : "curtidas"} · ${integer.format(unlikes)} ${unlikes === 1 ? "descurtida" : "descurtidas"}`,
                segments: [{ value: likes }, { value: unlikes, color: "var(--fq-chart-comparison)" }],
              }))}
            />
          ) : <p>Nenhuma peça curtida.</p>)}
        </LoadState>
      </DataPanel>
      <DataPanel title="Contatos de marketing" help="A lista mostra quem autorizou ofertas e quem removeu o cadastro. Envie ofertas somente aos contatos inscritos.">
        <LoadState loading={current.loading && !current.data} error={current.error} retry={current.reload}>
          {current.data && <>
            <SortableDataTable
              rowKey="id" rows={current.data.contacts} minWidth={320}
              caption="Contatos de marketing"
              emptyMessage="Nenhum contato cadastrado."
              columns={[
                { key: "name", label: "Contato", sortable: false,
                  render: (_, row) => <div className={s.storefrontContact}>
                    <Button variant="ghost" onClick={(event) => {
                      contactTrigger.current = event.currentTarget;
                      setSelected(row);
                    }}>
                      {row.name || row.phone}
                    </Button>
                    {row.name && <span>{row.phone}</span>}
                  </div> },
                { key: "unsubscribed_at", label: "Situação", sortable: false,
                  render: (_, row) => <Badge tone={row.unsubscribed_at ? "neutral" : "success"}>
                    {row.unsubscribed_at ? "Descadastrado" : "Inscrito"}
                  </Badge> },
                { key: "likes", label: "Curtidas", numeric: true, sortable: false },
                { key: "consented_at", label: "Adesão", sortable: false,
                  render: (_, row) => row.consented_at ? new Date(row.consented_at).toLocaleDateString("pt-BR") : "—" },
              ]}
            />
            <InterestsPages page={page} next={current.data.next_page} label="Páginas de contatos" onPage={setPage} />
          </>}
        </LoadState>
      </DataPanel>
      <Dialog open={Boolean(selected)} onOpenChange={(open) => { if (!open) setSelected(undefined); }}>
        {selected && (
          <DialogContent title={`Curtidas de ${selected.name || selected.phone}`}
            description="Veja as peças curtidas e descurtidas por este contato."
            onCloseAutoFocus={(event) => {
              if (!contactTrigger.current) return;
              event.preventDefault();
              contactTrigger.current.focus();
            }}
          >
            <ContactLikes key={selected.id} endpoint={endpoint + "/" + encodeURIComponent(selected.id)} />
          </DialogContent>
        )}
      </Dialog>
    </AnalysisGrid>
  );
}
