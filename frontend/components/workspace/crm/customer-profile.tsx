"use client";

import { useEffect, useRef, useState } from "react";
import { Alert } from "@/components/arc/alert/alert";
import { Badge } from "@/components/arc/badge/badge";
import { Button } from "@/components/arc/button/button";
import { Dialog, DialogContent } from "@/components/arc/dialog/dialog";
import { Select } from "@/components/arc/select/select";
import { Skeleton } from "@/components/arc/skeleton/skeleton";
import { Breakdown, ContextHelp } from "@/components/system/blocks";
import { useMutation, useResource } from "@/hooks/use-resource";
import { api } from "@/lib/api";
import type { SavedDateRange } from "@/components/system/date-range-filter";
import {
  type Channel,
  type Configuration,
  type CustomerDetail,
  type Provider,
  type PurchasePage,
  formatDate,
  providerNames,
  money,
} from "./crm-types";
import s from "./crm.module.css";

const BDC_STATUS: Record<string, string> = {
  pending: "Consulta em andamento",
  not_found: "Cadastro complementar não localizado",
  missing_cpf: "CPF ausente ou inválido no ERP",
  unavailable: "Integração indisponível",
  identity_mismatch: "A identidade retornada não pôde ser confirmada",
  unknown: "O provedor não confirmou a consulta",
  provider_error: "A consulta ao provedor falhou",
};
type Enrichment = {
  status: string;
  cpf?: string;
  eligible_for_first_use?: boolean;
  last_success?: string;
  fields?: { name?: string; birth_date?: string; registration_status?: string };
};

function EnrichmentFields({
  path,
  profile,
}: {
  path: string;
  profile: CustomerDetail;
}) {
  const request = useResource<Enrichment>(path);
  const mutation = useMutation(request.reload);
  const first = useRef(false);
  const execute = mutation.execute;
  useEffect(() => {
    if (!request.data?.eligible_for_first_use || first.current) return;
    first.current = true;
    void execute(path, { refresh: false });
  }, [request.data?.eligible_for_first_use, execute, path]);
  useEffect(() => {
    if (request.data?.status !== "pending") return;
    const timer = setInterval(() => void request.reload(), 2000);
    return () => clearInterval(timer);
  }, [request.data?.status, request.reload]);
  const entry = request.data;
  const fields = entry?.fields;
  if (entry?.status === "disabled") return null;
  return (
    <section className={s.flow} aria-label="Dados cadastrais">
      <div className={s.toolbar}>
        <strong>Dados cadastrais</strong>
        {entry &&
          !["missing_cpf", "unavailable", "disabled"].includes(
            entry.status,
          ) && (
            <Button
              variant="secondary"
              size="sm"
              loading={mutation.pending}
              disabled={entry.status === "pending"}
              onClick={() => void execute(path, { refresh: true })}
            >
              Atualizar dados
            </Button>
          )}
      </div>
      {request.error || mutation.error ? (
        <Alert tone="warning" title={request.error || mutation.error} />
      ) : (
        entry &&
        BDC_STATUS[entry.status] && (
          <p role="status" className={s.muted}>
            {BDC_STATUS[entry.status]}
          </p>
        )
      )}
      {entry?.cpf && (
        <span>
          CPF {entry.cpf}{" "}
          <Badge tone="neutral" size="sm">
            Varejonline
          </Badge>
        </span>
      )}
      {fields?.name && fields.name !== profile.customer.name && (
        <span>
          Nome cadastral {fields.name}{" "}
          <Badge tone="neutral" size="sm">
            BigDataCorp
          </Badge>
        </span>
      )}
      {(profile.erp_birth_date || fields?.birth_date) && (
        <span>
          Nascimento{" "}
          {formatDate(profile.erp_birth_date || fields?.birth_date || null)}{" "}
          <Badge tone="neutral" size="sm">
            {profile.erp_birth_date ? "Varejonline" : "BigDataCorp"}
          </Badge>
          {profile.erp_birth_date &&
            fields?.birth_date &&
            fields.birth_date !== profile.erp_birth_date && (
              <>
                {" "}
                <ContextHelp
                  label="Nascimento na BigDataCorp"
                  summary="O cadastro cadastral diverge do ERP"
                >
                  A BigDataCorp registra {formatDate(fields.birth_date)}. A data
                  do ERP permanece como principal.
                </ContextHelp>
              </>
            )}
        </span>
      )}
      {fields?.registration_status && (
        <span>
          Situação cadastral {fields.registration_status}{" "}
          <Badge tone="neutral" size="sm">
            BigDataCorp
          </Badge>
        </span>
      )}
      {entry?.last_success && (
        <span className={s.muted}>
          Última consulta concluída em {formatDate(entry.last_success)}
        </span>
      )}
    </section>
  );
}

function OrderLines({
  path,
  order,
}: {
  path: string;
  order: PurchasePage["timeline"][number];
}) {
  const [offset, setOffset] = useState(0);
  const page = useResource<Pick<typeof order, "lines" | "lines_more">>(
    offset ? `${path}&offset=${offset}` : null,
  );
  const current = offset ? page.data : order;
  return (
    <>
      {page.loading && <Skeleton lines={3} label="Carregando itens" />}
      {page.error && <Alert tone="warning" title={page.error} />}
      {current &&
        (current.lines.length ? (
          <ul>
            {current.lines.map((line, index) => (
              <li key={index}>
                {line.quantity} × {line.description || "Item sem descrição"} ·{" "}
                {money(line.total)}
                {!!Object.keys(line.traits).length && (
                  <span className={s.muted}>
                    {" "}
                    · {Object.values(line.traits).join(" · ")}
                  </span>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <p className={s.muted}>Itens indisponíveis nesta consulta.</p>
        ))}
      {(offset > 0 || current?.lines_more) && (
        <div className={s.controls}>
          <Button
            variant="ghost"
            disabled={!offset}
            onClick={() => setOffset(Math.max(0, offset - 25))}
          >
            Itens anteriores
          </Button>
          <Button
            variant="ghost"
            disabled={!current?.lines_more}
            onClick={() => setOffset(offset + 25)}
          >
            Mais itens
          </Button>
        </div>
      )}
    </>
  );
}

export function CustomerProfile({
  base,
  customerId,
  range,
  config,
  channels,
  onClose,
  onConversation,
  reload,
  trigger,
}: {
  base: string;
  customerId: string;
  range?: SavedDateRange;
  config: Configuration;
  channels: Channel[];
  onClose: () => void;
  onConversation: (id: string) => void;
  reload: () => Promise<void>;
  trigger: HTMLElement | null;
}) {
  const path = `${base}/customers/${customerId}`;
  const request = useResource<CustomerDetail>(
    path + (range ? `?start=${range.start}&end=${range.end}` : ""),
  );
  const mutation = useMutation(async () => {
    await request.reload();
    await reload();
  });
  const [phone, setPhone] = useState("");
  const [provider, setProvider] = useState<Provider | "">("");
  const [opening, setOpening] = useState(false);
  const [error, setError] = useState("");
  const [purchaseOffset, setPurchaseOffset] = useState(0);
  const active = channels.filter(
    (item) => item.available && item.status === "connected",
  );
  const detail = request.data;
  const purchasePage = useResource<PurchasePage>(
    detail && purchaseOffset
      ? `${path}/purchases?start=${detail.start}&end=${detail.end}&offset=${purchaseOffset}`
      : null,
  );
  const purchases = purchaseOffset ? purchasePage.data : detail;
  const selectedPhone = phone || detail?.phones[0] || "";
  const selectedProvider = provider || active[0]?.provider || "";
  async function open() {
    setOpening(true);
    setError("");
    try {
      const result = await api(`${base}/conversations`, {
        method: "POST",
        body: JSON.stringify({
          customer_id: customerId,
          provider: selectedProvider,
          phone: selectedPhone,
        }),
      });
      onConversation(result.id);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setOpening(false);
    }
  }
  return (
    <Dialog
      open
      onOpenChange={(value) => {
        if (!value) onClose();
      }}
    >
      <DialogContent
        title={detail?.customer.name || "Perfil do cliente"}
        className={s.detail}
        description={
          detail
            ? `Compras de ${formatDate(detail.start)} a ${formatDate(detail.end)} · BRL`
            : "Histórico de relacionamento"
        }
        onCloseAutoFocus={(event) => {
          if (trigger?.isConnected) {
            event.preventDefault();
            trigger.focus();
          }
        }}
      >
        {!detail && !request.error && (
          <Skeleton lines={5} label="Carregando perfil do cliente" />
        )}
        {request.error && (
          <Alert tone="danger" title={request.error}>
            <Button variant="secondary" onClick={() => void request.reload()}>
              Tentar novamente
            </Button>
          </Alert>
        )}
        {detail && (
          <div className={s.flow}>
            <dl className={s.metrics}>
              <div>
                <dt>Compras após devoluções</dt>
                <dd>{money(detail.net_spend)}</dd>
              </div>
              <div>
                <dt>Visitas no período</dt>
                <dd>{detail.customer.period_visits}</dd>
              </div>
              <div>
                <dt>Última compra conhecida</dt>
                <dd>{formatDate(detail.customer.last_purchase)}</dd>
              </div>
              <div>
                <dt>Recência no fim do período</dt>
                <dd>
                  {detail.customer.recency_days == null
                    ? "—"
                    : `${detail.customer.recency_days} dias`}
                </dd>
              </div>
              <div>
                <dt>Intervalo mediano</dt>
                <dd>
                  {detail.customer.interval_days == null
                    ? "Sem repetição observada"
                    : `${detail.customer.interval_days} dias`}
                </dd>
              </div>
              <div>
                <dt>Descontos observados</dt>
                <dd>
                  {money(detail.customer.discount)}
                  {detail.customer.discount_records > 0 && (
                    <small className={s.muted}>
                      {" "}
                      · {detail.customer.discount_records}/
                      {detail.customer.orders} compras
                    </small>
                  )}
                </dd>
              </div>
            </dl>
            <div className={s.controls}>
              <Badge tone="neutral">
                {detail.customer.visits >= 2
                  ? "Recorrente"
                  : detail.customer.visits
                    ? "Uma visita"
                    : "Sem compra observada"}
              </Badge>
              <ContextHelp
                label="Como ler o relacionamento"
                summary="Base de compras identificadas no ERP"
              >
                O segmento usa dias distintos com compras até o fim do período.
                Compras canceladas ficam de fora. Devoluções identificadas no
                período reduzem o total quando o valor está disponível. Os
                atributos resumem as linhas de compra
                observadas nos registros disponíveis.
              </ContextHelp>
              <Badge tone="neutral">
                {detail.opt_out
                  ? "Opt-out registrado"
                  : detail.consent
                    ? "WhatsApp autorizado no ERP"
                    : "Sem autorização no ERP"}
              </Badge>
            </div>
            {!!detail.unknown_returns && (
              <Alert
                tone="warning"
                title="Há devoluções sem valor registrado"
              />
            )}
            {Object.entries(detail.trait_labels ?? {}).map(([key, label]) =>
              detail.traits[key]?.length ? (
                <section aria-label={label} key={key}>
                  <strong>{label}</strong>
                  <Breakdown
                    rows={detail.traits[key].map(({ label, units }) => ({
                      label,
                      value: units,
                      formatted: String(units),
                    }))}
                    valueLabel="Unidades observadas"
                  />
                </section>
              ) : null,
            )}
            <section
              className={s.timeline}
              aria-label="Histórico de compras e devoluções"
            >
              <strong>Compras e devoluções</strong>
              {purchasePage.error && (
                <Alert tone="warning" title={purchasePage.error} />
              )}
              {purchasePage.loading && (
                <Skeleton lines={4} label="Carregando compras" />
              )}
              {purchases && !purchases.timeline.length && (
                <span className={s.muted}>
                  Sem compras identificadas no período.
                </span>
              )}
              {purchases?.timeline.map((item) => (
                <details key={item.id}>
                  <summary>
                    {formatDate(item.day)} ·{" "}
                    {item.kind === "sale" ? "Compra" : "Devolução"} ·{" "}
                    {money(item.amount)}
                    {item.discount != null && (
                      <>
                        {" "}
                        · Desconto {money(item.discount)}
                        {item.discount_rate != null &&
                          ` (${new Intl.NumberFormat("pt-BR", { style: "percent", maximumFractionDigits: 1 }).format(item.discount_rate)})`}
                      </>
                    )}
                  </summary>
                  <OrderLines
                    order={item}
                    path={`${path}/purchases/${encodeURIComponent(item.id)}/lines?start=${detail.start}&end=${detail.end}`}
                  />
                </details>
              ))}
              {(purchaseOffset > 0 || purchases?.timeline_more) && (
                <div className={s.controls}>
                  <Button
                    variant="secondary"
                    disabled={!purchaseOffset}
                    onClick={() =>
                      setPurchaseOffset(Math.max(0, purchaseOffset - 20))
                    }
                  >
                    Compras anteriores
                  </Button>
                  <span>
                    {purchaseOffset + 1}–
                    {Math.min(purchaseOffset + 20, detail.timeline_total)} de{" "}
                    {detail.timeline_total}
                  </span>
                  <Button
                    variant="secondary"
                    disabled={!purchases?.timeline_more}
                    onClick={() => setPurchaseOffset(purchaseOffset + 20)}
                  >
                    Mais antigas
                  </Button>
                </div>
              )}
            </section>
            {config.enrichment &&
              (config.enrichment_available ? (
                <EnrichmentFields
                  path={`${path}/enrichment`}
                  profile={detail}
                />
              ) : (
                <div className={s.controls}>
                  <strong>Dados cadastrais</strong>
                  <Badge tone="neutral">Em breve</Badge>
                </div>
              ))}
            {config.manage && (
              <Select
                label="Responsável pela carteira"
                value={detail.customer.assignee || "unassigned"}
                options={[
                  { value: "unassigned", label: "Sem responsável" },
                  ...Object.entries(config.team).map(([value, label]) => ({
                    value,
                    label,
                  })),
                ]}
                onValueChange={(value) =>
                  void mutation.execute(
                    `${path}/assignment`,
                    { assignee: value === "unassigned" ? null : value },
                    "PUT",
                  )
                }
              />
            )}
            {(mutation.error || error) && (
              <Alert tone="danger" title={mutation.error || error} />
            )}
            {!!active.length && !!detail.phones.length && (
              <div className={s.controls}>
                {detail.phones.length > 1 && (
                  <Select
                    label="Número cadastrado"
                    value={selectedPhone}
                    onValueChange={setPhone}
                    options={detail.phones.map((value) => ({
                      value,
                      label: `+${value}`,
                    }))}
                  />
                )}
                {active.length > 1 && (
                  <Select
                    label="Canal"
                    value={selectedProvider}
                    onValueChange={(value) => setProvider(value as Provider)}
                    options={active.map(({ provider: value }) => ({
                      value,
                      label: providerNames[value],
                    }))}
                  />
                )}
                <Button loading={opening} onClick={() => void open()}>
                  Abrir conversa
                </Button>
              </div>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
