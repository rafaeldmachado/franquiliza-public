"use client";

import { useRef, useState } from "react";
import { Temporal } from "@js-temporal/polyfill";
import { Tabs, TabsList, TabsTrigger } from "@/components/arc/tabs/tabs";
import { Drawer, DrawerContent } from "@/components/arc/drawer/drawer";
import { Button } from "@/components/arc/button/button";
import { Input } from "@/components/arc/input/input";
import { Textarea } from "@/components/arc/textarea/textarea";
import { Select } from "@/components/arc/select/select";
import { Checkbox } from "@/components/arc/checkbox/checkbox";
import { Badge } from "@/components/arc/badge/badge";
import { FilterSelect } from "@/components/system/blocks";
import { useMutation } from "@/hooks/use-resource";
import { SaveState } from "./ui";
import { BiMetrics, BiTables, biValue } from "./bi-panels";
import type { BiCatalog, BiReport } from "./bi-types";
import s from "./retail-bi.module.css";

const views = [
  { value: "queue", label: "Fila para contato" },
  { value: "agenda", label: "Próximas ações" },
  { value: "all", label: "Buscar cliente" },
  { value: "history", label: "Histórico" },
  { value: "results", label: "Retorno às compras" },
];
export const outcomes = [
  ["no_response", "Sem resposta"],
  ["not_now", "Sem interesse agora"],
  ["interested", "Interesse / pediu opções"],
  ["callback", "Retorno combinado"],
  ["purchase_reported", "Compra relatada — conferir no ERP"],
  ["opt_out", "Não deseja contato"],
  ["invalid_contact", "Contato inválido"],
  ["consent_restored", "Autorizou retomar contato"],
].map(([value, label]) => ({ value, label }));
const channels = [
  { value: "whatsapp", label: "WhatsApp" },
  { value: "phone", label: "Telefone" },
  { value: "email", label: "Email" },
  { value: "in_person", label: "Presencial" },
];
export type CustomerFilters = {
  view: string;
  channel: string;
  seller: string;
  cooldown: string;
  pause: string;
  revisions: boolean;
};
export function CustomerNavigation({
  filters,
  onChange,
  identity,
}: {
  filters: CustomerFilters;
  onChange: (next: Partial<CustomerFilters>) => void;
  identity: boolean;
}) {
  return (
    <Tabs value={filters.view} onValueChange={(view) => onChange({ view })}>
      <TabsList aria-label="Relacionamento com clientes">
        {views
          .filter((v) => identity || v.value !== "history")
          .map((v) => (
            <TabsTrigger key={v.value} value={v.value}>
              {v.label}
            </TabsTrigger>
          ))}
      </TabsList>
    </Tabs>
  );
}
export function CustomerFilterFields({
  filters,
  onChange,
  data,
}: {
  filters: CustomerFilters;
  onChange: (next: Partial<CustomerFilters>) => void;
  data?: BiReport;
}) {
  return (
    <>
      <FilterSelect
        label="Canal disponível"
        value={filters.channel}
        onValueChange={(channel) => onChange({ channel })}
        options={[
          { value: "all", label: "Todos os canais" },
          ...channels.filter((c) => c.value !== "in_person"),
        ]}
      />
      <FilterSelect
        label="Responsável"
        value={filters.seller || "all"}
        onValueChange={(seller) =>
          onChange({ seller: seller === "all" ? "" : seller })
        }
        options={[
          { value: "all", label: "Todos os responsáveis" },
          ...(data?.sellers || []).map((seller) => ({
            value: seller.id,
            label: seller.name,
          })),
        ]}
      />
      <FilterSelect
        label="Pausa após compra"
        value={filters.cooldown}
        onValueChange={(cooldown) => onChange({ cooldown })}
        options={[0, 15, 30, 45, 60, 90].map((n) => ({
          value: String(n),
          label: `Compra · ${n} dias`,
        }))}
      />
      <FilterSelect
        label="Pausa após abordagem"
        value={filters.pause}
        onValueChange={(pause) => onChange({ pause })}
        options={[7, 14, 21, 30].map((n) => ({
          value: String(n),
          label: `Abordagem · ${n} dias`,
        }))}
      />
      {filters.view === "history" && (
        <Checkbox
          label="Incluir correções e anulações"
          checked={filters.revisions}
          onCheckedChange={(checked) =>
            onChange({ revisions: checked === true })
          }
        />
      )}
    </>
  );
}
function localInput(value: string, timezone: string) {
  return Temporal.Instant.from(value)
    .toZonedDateTimeISO(timezone)
    .toPlainDateTime()
    .toString({ smallestUnit: "minute" });
}
function ContactForm({
  row,
  data,
  storeId,
  reload,
  close,
}: {
  row: Record<string, unknown>;
  data: BiReport;
  storeId: string;
  reload: () => Promise<void>;
  close: () => void;
}) {
  const revision = Boolean(row.contact_id && row.at);
  const [at, setAt] = useState(
    localInput(
      String(revision ? row.at : new Date().toISOString()),
      data.meta.timezone,
    ),
  );
  const [nextAt, setNextAt] = useState(
    row.next_at ? localInput(String(row.next_at), data.meta.timezone) : "",
  );
  const [seller, setSeller] = useState(
    String(row.seller_id || row.assigned_seller_id || ""),
  );
  const [channel, setChannel] = useState(String(row.channel || "whatsapp"));
  const [outcome, setOutcome] = useState(String(row.outcome || "no_response"));
  const [action, setAction] = useState(String(row.next_action || "")),
    [note, setNote] = useState(String(row.note || ""));
  const [agreed, setAgreed] = useState(Boolean(row.agreed)),
    [voided, setVoided] = useState(Boolean(row.void)),
    [reason, setReason] = useState("");
  const operationKeys = useRef(new Map<string, string>());
  const mutation = useMutation(reload);
  return (
    <form
      className={s.contactForm}
      onSubmit={async (event) => {
        event.preventDefault();
        const instant = (v: string) =>
          Temporal.PlainDateTime.from(v)
            .toZonedDateTime(data.meta.timezone)
            .toInstant()
            .toString();
        const body = {
          connection_id: data.meta.connection_id,
          party_id: row.party_id,
          seller_id: seller,
          at: instant(at),
          channel,
          outcome,
          next_action: action,
          next_at: nextAt ? instant(nextAt) : null,
          note,
          agreed,
          void: voided,
          reason,
          previous_event_id: revision ? row.id : null,
        };
        const fingerprint = JSON.stringify(body);
        if (!operationKeys.current.has(fingerprint))
          operationKeys.current.set(fingerprint, crypto.randomUUID());
        const path = `/stores/${storeId}/bi/customers/contacts${revision ? `/${row.contact_id}/revisions` : ""}`;
        if (
          await mutation.execute(
            path,
            body,
            "POST",
            operationKeys.current.get(fingerprint),
          )
        )
          close();
      }}
    >
      <h3>{revision ? "Corrigir registro" : "Registrar abordagem"}</h3>
      <p className={s.note}>
        O registro é compartilhado com a equipe. Ele não envia mensagens.
      </p>
      <Select
        label="Responsável pela abordagem"
        required
        value={seller}
        onValueChange={setSeller}
        options={(data.sellers || [])
          .filter((x) => x.active || x.id === seller)
          .map((x) => ({ value: x.id, label: x.name }))}
      />
      <Input
        label={`Quando · ${data.meta.timezone}`}
        type="datetime-local"
        required
        value={at}
        onChange={(e) => setAt(e.target.value)}
      />
      <div className={s.two}>
        <Select
          label="Canal utilizado"
          value={channel}
          onValueChange={setChannel}
          options={channels}
        />
        <Select
          label="Resultado"
          value={outcome}
          onValueChange={setOutcome}
          options={outcomes}
        />
      </div>
      <Input
        label="Próxima ação"
        required
        minLength={2}
        maxLength={500}
        value={action}
        onChange={(e) => setAction(e.target.value)}
        placeholder="Ex.: confirmar opções solicitadas"
      />
      <Input
        label="Data da próxima ação"
        type="datetime-local"
        required={outcome === "callback" || agreed}
        value={nextAt}
        onChange={(e) => setNextAt(e.target.value)}
      />
      <Checkbox
        label="Retorno combinado com o cliente"
        checked={agreed}
        onCheckedChange={(checked) => setAgreed(checked === true)}
      />
      <Textarea
        label="Observações"
        maxLength={2000}
        value={note}
        onChange={(e) => setNote(e.target.value)}
        required={outcome === "consent_restored"}
      />
      {revision && (
        <>
          <Checkbox
            label="Anular esta abordagem"
            checked={voided}
            onCheckedChange={(checked) => setVoided(checked === true)}
          />
          <Input
            label="Motivo da correção ou anulação"
            required
            minLength={3}
            maxLength={500}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
          />
          <p className={s.note}>
            O registro original será preservado. Uma alteração concorrente exige
            atualizar o histórico.
          </p>
        </>
      )}
      <SaveState {...mutation} />
      <Button type="submit" loading={mutation.pending}>
        {revision ? "Salvar correção" : "Registrar abordagem"}
      </Button>
    </form>
  );
}
export function CustomerDashboard({
  data,
  catalog,
  storeId,
  offset,
  loading,
  onPage,
  reload,
}: {
  data: BiReport;
  catalog: BiCatalog;
  storeId: string;
  offset: number;
  loading: boolean;
  onPage: (n: number) => void;
  reload: () => Promise<void>;
}) {
  const [selected, setSelected] = useState<Record<string, unknown> | null>(
    null,
  );
  const identity = catalog.capabilities.customer_identity;
  const primary = data.tables.filter(
    (t) =>
      ![
        "relationship-owners",
        "relationship-reference",
        "relationship-situations",
      ].includes(t.id),
  );
  const descriptors: [
    string,
    string,
    "date" | "money" | "integer" | "percent" | "text",
  ][] = [
    ["assigned_seller", "Responsável atual", "text"],
    ["assignment_reason", "Critério de atribuição", "text"],
    ["previous_seller", "Último responsável", "text"],
    ["first_purchase", "Primeira compra", "date"],
    ["last_purchase", "Última compra", "date"],
    ["recency_days", "Dias desde a compra", "integer"],
    ["orders", "Pedidos", "integer"],
    ["visits", "Dias com compra", "integer"],
    ["interval_days", "Intervalo mediano (dias)", "integer"],
    ["interval_source", "Origem do intervalo", "text"],
    ["relationship_spend", "Valor histórico da relação", "money"],
    ["spend_12m", "Valor nos últimos 12 meses", "money"],
    ["relationship_ticket", "Ticket histórico", "money"],
    ["spend", "Receita histórica ajustada", "money"],
    ["return_rate", "Retorno histórico da coorte", "percent"],
    ["sample", "Amostra da coorte", "integer"],
    ["cohort_returns", "Retornos da coorte", "integer"],
    ["priority", "Índice de prioridade", "money"],
    ["purchase_profile", "Perfil de compras · 12 meses", "text"],
    ["pause_reason", "Pausa vigente", "text"],
  ];
  return (
    <div className={s.workspace}>
      <BiMetrics items={data.metrics} currency={data.meta.currency} />
      {data.base_count != null && (
        <p className={s.muted}>
          {new Intl.NumberFormat("pt-BR").format(data.base_count)} clientes
          identificados no histórico conhecido · prioridade orienta a fila; não
          é promessa de conversão.
        </p>
      )}
      <BiTables
        items={primary}
        currency={data.meta.currency}
        offset={offset}
        loading={loading}
        onPage={onPage}
        start={data.meta.start}
        end={data.meta.end}
        timezone={data.meta.timezone}
        rowAction={
          identity && data.customer_view !== "results"
            ? (row) => (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => setSelected(row)}
                >
                  {data.customer_view === "history"
                    ? `Revisar ${row.customer}`
                    : String(row.customer)}
                </Button>
              )
            : undefined
        }
      />
      <BiTables
        items={data.tables.filter((t) =>
          [
            "relationship-owners",
            "relationship-reference",
            "relationship-situations",
          ].includes(t.id),
        )}
        currency={data.meta.currency}
        offset={0}
        loading={loading}
        onPage={onPage}
        start={data.meta.start}
        end={data.meta.end}
        timezone={data.meta.timezone}
      />
      <Drawer
        open={Boolean(selected)}
        onOpenChange={(open) => {
          if (!open) setSelected(null);
        }}
      >
        <DrawerContent
          title={String(selected?.customer || "Cliente")}
          description={
            selected?.situation
              ? String(selected.situation)
              : "Histórico compartilhado de relacionamento"
          }
        >
          {selected && (
            <div className={s.profile}>
              {!selected.at && (
                <>
                  <div className={s.actions}>
                    <Badge
                      tone={selected.whatsapp_consent ? "success" : "neutral"}
                    >
                      WhatsApp:{" "}
                      {selected.whatsapp_consent
                        ? "autorizado"
                        : "sem autorização"}
                    </Badge>
                    <Badge
                      tone={selected.email_consent ? "success" : "neutral"}
                    >
                      Email:{" "}
                      {selected.email_consent
                        ? "autorizado"
                        : "sem autorização"}
                    </Badge>
                  </div>
                  <dl>
                    {descriptors.map(
                      ([key, label, format]) =>
                        selected[key] != null && (
                          <div key={key}>
                            <dt>{label}</dt>
                            <dd>
                              {biValue(
                                selected[key],
                                format,
                                data.meta.currency,
                              )}
                            </dd>
                          </div>
                        ),
                    )}
                  </dl>
                  <div>
                    <h3>Dados de contato</h3>
                    <p className={s.note}>
                      {String(selected.document || "Documento não informado")}
                    </p>
                    <p className={s.note}>
                      {Array.isArray(selected.emails)
                        ? selected.emails
                            .map((v) =>
                              typeof v === "string" ? v : JSON.stringify(v),
                            )
                            .join(", ")
                        : "Email não informado"}
                    </p>
                    <p className={s.note}>
                      {Array.isArray(selected.phones)
                        ? selected.phones
                            .map((v) =>
                              typeof v === "string"
                                ? v
                                : `${v.ddi ? `+${v.ddi} ` : ""}(${v.ddd || ""}) ${v.numero || ""}`,
                            )
                            .join(", ")
                        : "Telefone não informado"}
                    </p>
                  </div>
                </>
              )}
              {catalog.capabilities.customer_write &&
                Boolean(selected.party_id) && (
                  <ContactForm
                    key={String(selected.id)}
                    row={selected}
                    data={data}
                    storeId={storeId}
                    reload={reload}
                    close={() => setSelected(null)}
                  />
                )}
            </div>
          )}
        </DrawerContent>
      </Drawer>
    </div>
  );
}
