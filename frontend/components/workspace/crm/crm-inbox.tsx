"use client";

import { useEffect, useRef, useState } from "react";
import { MessageSquare } from "lucide-react";
import { Alert } from "@/components/arc/alert/alert";
import { Badge } from "@/components/arc/badge/badge";
import { Button } from "@/components/arc/button/button";
import { Dialog, DialogContent } from "@/components/arc/dialog/dialog";
import { Input } from "@/components/arc/input/input";
import { SearchField } from "@/components/arc/search-field/search-field";
import { Select } from "@/components/arc/select/select";
import { Skeleton } from "@/components/arc/skeleton/skeleton";
import { Textarea } from "@/components/arc/textarea/textarea";
import {
  ContextHelp,
  DataPanel,
  FilterBar,
  FilterSelect,
} from "@/components/system/blocks";
import { NothingHere } from "@/components/workspace/ui";
import { useMutation, useResource } from "@/hooks/use-resource";
import { api } from "@/lib/api";
import {
  type Channel,
  type Configuration,
  type Conversation,
  type CustomerMap,
  type Message,
  type Rate,
  type Template,
  categoryNames,
  dateTime,
  formatDate,
  money,
  providerNames,
  statusNames,
} from "./crm-types";
import s from "./crm.module.css";
import { TemplateSearch, useTemplatePages } from "./crm-templates";

type Thread = Conversation & { messages: Message[]; more: boolean };
type Cursor = { before: string; before_id: string };
const templateKey = (template: Template) =>
  `${template.name}:${template.language}`;
const languages: Record<string, string> = {
  pt_BR: "Português (Brasil)",
  en_US: "Inglês (EUA)",
  es: "Espanhol",
};

function MessageCost({ message }: { message: Message }) {
  const details = message.details;
  if (!details.category) return null;
  const usage = details.usage;
  const actual = usage?.meta_actual;
  const rate = usage ? usage.rate : details.estimate;
  const estimate = usage ? usage.meta_estimate : rate?.amount;
  const currency =
    usage?.currency || rate?.currency || details.billing_currency;
  const category = usage?.category || details.category;
  const cost =
    actual === "0"
      ? "Meta · isenção confirmada"
      : estimate && currency
        ? `Meta estimada · ${money(estimate, currency)}`
        : "Custo Meta desconhecido";
  return (
    <div className={s.muted}>
      {categoryNames[category] || category} · {cost}{" "}
      <ContextHelp
        label="Composição do custo"
        summary="Custos por mensagem entregue"
      >
        {rate && (
          <p>
            {rate.market} · faixa {rate.tier} · {rate.currency} · vigência de{" "}
            {formatDate(rate.effective_on)}.{" "}
            <a href={rate.source} target="_blank" rel="noreferrer">
              Tabela da Meta · {rate.version}
            </a>
          </p>
        )}
        <p>
          {details.provider_fee != null && currency
            ? `Taxa informada do provedor: ${money(details.provider_fee, currency)}`
            : "Taxa do provedor desconhecida."}
        </p>
      </ContextHelp>
    </div>
  );
}

function Voice({ base, onClose }: { base: string; onClose: () => void }) {
  const profile = useResource<{
    samples: number;
    preferences: Record<string, number | null>;
  }>(`${base}/voice`);
  const mutation = useMutation(profile.reload);
  const labels: Record<string, string> = {
    short: "Mensagens breves",
    greeting: "Saudações",
    contractions: "Contrações",
    emoji: "Emoji",
    short_sentences: "Frases curtas",
  };
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent
        title="Minha escrita"
        description="Preferências observadas em rascunhos que você enviou nesta loja."
      >
        <div className={s.flow}>
          {!profile.data && (
            <Skeleton lines={3} label="Carregando preferências" />
          )}
          {profile.data && (
            <span>
              {profile.data.samples}{" "}
              {profile.data.samples === 1
                ? "rascunho enviado"
                : "rascunhos enviados"}
            </span>
          )}
          {!!profile.data?.samples && (
            <dl className={s.metrics}>
              {Object.entries(labels).map(([key, label]) => (
                <div key={key}>
                  <dt>{label}</dt>
                  <dd>
                    {Math.round((profile.data?.preferences[key] || 0) * 100)}%
                  </dd>
                </div>
              ))}
            </dl>
          )}
          {(mutation.error || profile.error) && (
            <Alert tone="danger" title={mutation.error || profile.error} />
          )}
          <Button
            variant="secondary"
            loading={mutation.pending}
            disabled={!profile.data?.samples}
            onClick={() =>
              void mutation.execute(`${base}/voice`, undefined, "DELETE")
            }
          >
            Redefinir preferências
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function Composer({
  base,
  thread,
  config,
  reload,
}: {
  base: string;
  thread: Thread;
  config: Configuration;
  reload: () => Promise<void>;
}) {
  const open =
    !!thread.service_until &&
    new Date(thread.service_until).getTime() > Date.now();
  const hasInbound = !!thread.last_inbound;
  const [intention, setIntention] = useState<"reply" | "promotion">(
    hasInbound ? "reply" : "promotion",
  );
  const [body, setBody] = useState("");
  const [draftId, setDraftId] = useState<string>();
  const [pending, setPending] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");
  const [template, setTemplate] = useState<Template | null>(null);
  const [variables, setVariables] = useState<string[]>([]);
  const [showVoice, setShowVoice] = useState(false);
  const operation = useRef<{ id: string; fingerprint: string } | null>(null);
  const meta = thread.provider === "meta";
  const needsTemplate = meta && (intention === "promotion" || !open);
  const available = useTemplatePages(
    needsTemplate ? `${base}/templates` : null,
    intention === "promotion" ? "MARKETING" : "UTILITY",
  );
  const choices = (available.data?.items || []).filter(
    (item) =>
      item.supported &&
      item.status === "APPROVED" &&
      item.category === (intention === "promotion" ? "marketing" : "utility"),
  );
  if (
    template &&
    !choices.some((item) => templateKey(item) === templateKey(template))
  )
    choices.unshift(template);
  const category = template?.category || (!needsTemplate ? "service" : "");
  const quote = useResource<{
    rate: Rate | null;
    currency: string | null;
    provider_fee: string | null;
  }>(
    meta && category
      ? `${base}/conversations/${thread.id}/estimate?category=${category}`
      : null,
  );
  const canSend =
    thread.status === "connected" &&
    (intention === "reply" || !!thread.customer_id) &&
    (needsTemplate
      ? !!template && variables.every((value) => value.trim())
      : !!body.trim() && (intention !== "reply" || open));
  async function send() {
    if (!canSend || pending) return;
    setPending(true);
    setStatus("");
    setError("");
    const payload = JSON.stringify({
      intent: intention,
      ...(needsTemplate
        ? {
            template_name: template!.name,
            language: template!.language,
            params: variables,
          }
        : { body, draft_id: draftId }),
    });
    if (operation.current?.fingerprint !== payload) {
      operation.current = { id: crypto.randomUUID(), fingerprint: payload };
    }
    try {
      const result: Message = await api(
        `${base}/conversations/${thread.id}/messages`,
        {
          method: "POST",
          headers: { "Idempotency-Key": operation.current.id },
          body: payload,
        },
      );
      setStatus(statusNames[result.status] || result.status);
      if (result.details.error) setError(result.details.error);
      if (["accepted", "sent", "delivered", "read"].includes(result.status)) {
        setBody("");
        setTemplate(null);
        setVariables([]);
        setDraftId(undefined);
        operation.current = null;
      } else if (result.status === "rejected") {
        operation.current = null;
      }
      await reload();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending(false);
    }
  }
  async function draft() {
    setError("");
    setStatus("");
    setPending(true);
    try {
      const result = await api(`${base}/conversations/${thread.id}/draft`, {
        method: "POST",
        body: JSON.stringify({ intent: intention }),
      });
      if (result.template) {
        setTemplate(result.template);
        setVariables(result.params);
      } else {
        setBody(result.body);
        setDraftId(result.id);
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending(false);
    }
  }
  return (
    <div className={s.flow}>
      <FilterBar>
        <FilterSelect
          label="Finalidade da mensagem"
          value={intention}
          onValueChange={(value) => {
            setIntention(value as "reply" | "promotion");
            setTemplate(null);
            setVariables([]);
            setDraftId(undefined);
          }}
          options={[
            ...(hasInbound
              ? [{ value: "reply", label: "Resposta ao cliente" }]
              : []),
            { value: "promotion", label: "Abordagem promocional" },
          ]}
        />
        {config.draft_enabled && (
          <>
            <Button
              variant="secondary"
              disabled={pending || thread.status !== "connected"}
              onClick={() => void draft()}
            >
              Sugerir rascunho
            </Button>
            <Button variant="ghost" onClick={() => setShowVoice(true)}>
              Minha escrita
            </Button>
          </>
        )}
      </FilterBar>
      {meta && (
        <span className={s.muted}>
          {open && thread.service_until
            ? `Janela de atendimento até ${dateTime(thread.service_until, config.timezone)}`
            : "Janela de 24 horas encerrada. Selecione um modelo aprovado."}
        </span>
      )}
      {needsTemplate ? (
        <>
          <TemplateSearch pages={available} />
          {available.error && <Alert tone="danger" title={available.error} />}
          {choices.length ? (
            <Select
              label="Modelo aprovado"
              value={template ? templateKey(template) : "none"}
              onValueChange={(value) => {
                const choice = choices.find(
                  (item) => templateKey(item) === value,
                );
                setTemplate(choice ?? null);
                setVariables(Array(choice?.params || 0).fill(""));
              }}
              options={[
                { value: "none", label: "Selecionar modelo" },
                ...choices.map((item) => ({
                  value: templateKey(item),
                  label: `${item.name} · ${languages[item.language] || item.language}`,
                })),
              ]}
            />
          ) : (
            !available.loading && (
              <span className={s.muted}>
                Nenhum modelo aprovado para esta finalidade.
              </span>
            )
          )}
          {template && (
            <>
              <p className={s.preview}>{template.body}</p>
              {variables.map((value, index) => (
                <Input
                  key={index}
                  label={`Variável ${index + 1}`}
                  value={value}
                  maxLength={300}
                  onChange={(event) =>
                    setVariables(
                      variables.map((item, i) =>
                        i === index ? event.target.value : item,
                      ),
                    )
                  }
                />
              ))}
            </>
          )}
        </>
      ) : (
        <Textarea
          label="Mensagem"
          value={body}
          onChange={(event) => setBody(event.target.value)}
          rows={3}
          maxLength={4096}
          placeholder="Escreva sua mensagem"
        />
      )}
      {meta && category && (
        <span className={s.muted}>
          {categoryNames[category]} ·{" "}
          {quote.data?.rate
            ? `Meta estimada ${money(quote.data.rate.amount, quote.data.rate.currency)}`
            : "Custo Meta desconhecido"}{" "}
          <ContextHelp
            label="Estimativa para entrega"
            summary="A cobrança depende da entrega e das regras da Meta"
          >
            {quote.data?.rate && (
              <p>
                {quote.data.rate.market} · {quote.data.rate.currency} · faixa{" "}
                {quote.data.rate.tier} · vigência de{" "}
                {formatDate(quote.data.rate.effective_on)}.{" "}
                <a
                  href={quote.data.rate.source}
                  target="_blank"
                  rel="noreferrer"
                >
                  Tabela da Meta · {quote.data.rate.version}
                </a>
              </p>
            )}
            <p>
              {quote.data?.provider_fee != null && quote.data.currency
                ? `Taxa informada do provedor ${money(quote.data.provider_fee, quote.data.currency)} por entrega.`
                : "Taxa do provedor desconhecida."}
            </p>
          </ContextHelp>
        </span>
      )}
      {error && <Alert tone="danger" title={error} />}
      {status && <span role="status">{status}</span>}
      <div className={s.controls}>
        <Button
          loading={pending}
          disabled={!canSend}
          onClick={() => void send()}
        >
          Enviar mensagem
        </Button>
      </div>
      {showVoice && <Voice base={base} onClose={() => setShowVoice(false)} />}
    </div>
  );
}

function AssignConversation({
  base,
  config,
  conversation,
  reload,
  onClose,
}: {
  base: string;
  config: Configuration;
  conversation: Conversation;
  reload: () => Promise<void>;
  onClose: () => void;
}) {
  const [search, setSearch] = useState("");
  const [link, setLink] = useState(conversation.customer_id || "");
  const [assignee, setAssignee] = useState(
    conversation.assignee || "unassigned",
  );
  const contacts = useResource<CustomerMap>(
    search.trim().length >= 2 && !conversation.customer_id
      ? `${base}/customers?include_summary=false&search=${encodeURIComponent(search.trim())}`
      : null,
  );
  const mutation = useMutation(reload);
  async function save() {
    if (
      await mutation.execute(
        `${base}/conversations/${conversation.id}/assignment`,
        {
          assignee: assignee === "unassigned" ? null : assignee,
          customer_id: link || null,
        },
        "PUT",
      )
    )
      onClose();
  }
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
    >
      <DialogContent
        title="Atribuir conversa"
        description="Confirme o cliente e o responsável da carteira."
      >
        <div className={s.flow}>
          <Select
            label="Responsável"
            value={assignee}
            onValueChange={setAssignee}
            options={[
              { value: "unassigned", label: "Sem responsável" },
              ...Object.entries(config.team).map(([value, label]) => ({
                value,
                label,
              })),
            ]}
          />
          {!conversation.customer_id && (
            <>
              <Input
                label="Buscar cliente no ERP"
                value={search}
                onChange={(event) => {
                  setSearch(event.target.value);
                  setLink("");
                }}
              />
              {!!contacts.data?.items.length && (
                <Select
                  label="Vincular cliente identificado"
                  value={link || "none"}
                  onValueChange={(value) => {
                    setLink(value === "none" ? "" : value);
                    const row = contacts.data?.items.find(
                      (item) => item.id === value,
                    );
                    if (row) setAssignee(row.assignee || "unassigned");
                  }}
                  options={[
                    { value: "none", label: "Apenas atribuir conversa" },
                    ...contacts.data.items.map((item) => ({
                      value: item.id,
                      label: `${item.name} · ${item.assignee_name || "Sem responsável"}`,
                    })),
                  ]}
                />
              )}
            </>
          )}
          {mutation.error && <Alert tone="danger" title={mutation.error} />}
          <Button loading={mutation.pending} onClick={() => void save()}>
            Salvar
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

export function CrmInbox({
  base,
  config,
  conversation,
  onConversation,
  onProfile,
  channels,
}: {
  base: string;
  config: Configuration;
  conversation: string;
  onConversation: (id: string) => void;
  onProfile: (id: string) => void;
  channels: Channel[];
}) {
  const [assignee, setAssignee] = useState("all");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [pages, setPages] = useState<Cursor[]>([]);
  const [history, setHistory] = useState<{ id: string; pages: Cursor[] }>({
    id: "",
    pages: [],
  });
  const [assign, setAssign] = useState(false);
  const historyPages = history.id === conversation ? history.pages : [];
  const listParams = new URLSearchParams({
    assignee: assignee === "all" ? "" : assignee,
    search: query,
    ...pages.at(-1),
  });
  const threadParams = new URLSearchParams(historyPages.at(-1) || {});
  const conversations = useResource<{ items: Conversation[]; more: boolean }>(
    `${base}/conversations?${listParams}`,
    pages.length ? 0 : 12000,
  );
  const thread = useResource<Thread>(
    conversation ? `${base}/conversations/${conversation}` : null,
    9000,
  );
  const archive = useResource<Thread>(
    conversation && historyPages.length
      ? `${base}/conversations/${conversation}?${threadParams}`
      : null,
  );
  const shown = historyPages.length ? archive.data : thread.data;
  const messages = useRef<HTMLDivElement>(null);
  useEffect(() => {
    setHistory({ id: conversation, pages: [] });
    setAssign(false);
  }, [conversation]);
  useEffect(() => {
    const timer = setTimeout(() => {
      setQuery(search.trim());
      setPages([]);
    }, 250);
    return () => clearTimeout(timer);
  }, [search]);
  const latestId = shown?.messages.at(-1)?.id;
  useEffect(() => {
    if (messages.current)
      messages.current.scrollTop = messages.current.scrollHeight;
  }, [latestId]);
  async function reload() {
    await Promise.all([thread.reload(), conversations.reload()]);
  }
  const current = thread.data;
  const inList = conversations.data?.items.find(
    (row) => row.id === conversation,
  );
  return (
    <div className={s.layout} data-active={!!conversation}>
      <DataPanel title="Conversas">
        <div className={s.conversations}>
          <SearchField
            label="Buscar conversas"
            labelHidden
            placeholder="Buscar conversas"
            value={search}
            onValueChange={setSearch}
          />
          {config.manage && (
            <FilterSelect
              label="Responsável pela conversa"
              value={assignee}
              onValueChange={(value) => {
                setAssignee(value);
                setPages([]);
              }}
              options={[
                { value: "all", label: "Toda a equipe" },
                { value: "unassigned", label: "Sem responsável" },
                ...Object.entries(config.team).map(([value, label]) => ({
                  value,
                  label,
                })),
              ]}
            />
          )}
          {conversations.error && (
            <Alert tone="danger" title={conversations.error} />
          )}
          {!conversations.data && !conversations.error && (
            <Skeleton lines={4} label="Carregando conversas" />
          )}
          {conversations.data?.items.map((item) => (
            <Button
              key={item.id}
              variant={item.id === conversation ? "secondary" : "ghost"}
              aria-pressed={item.id === conversation}
              onClick={() => onConversation(item.id)}
            >
              {item.title}
            </Button>
          ))}
          {conversations.data && !conversations.data.items.length && (
            <NothingHere
              icon={<MessageSquare />}
              title="Sem conversas"
              description="As conversas autorizadas desta loja aparecem aqui."
            />
          )}
          {(pages.length > 0 || conversations.data?.more) && (
            <div className={s.controls}>
              <Button
                variant="secondary"
                disabled={!pages.length}
                onClick={() => setPages(pages.slice(0, -1))}
              >
                Anterior
              </Button>
              <Button
                variant="secondary"
                disabled={!conversations.data?.more}
                onClick={() => {
                  const last = conversations.data?.items.at(-1);
                  if (last)
                    setPages([
                      ...pages,
                      { before: last.last_at, before_id: last.id },
                    ]);
                }}
              >
                Próxima
              </Button>
            </div>
          )}
        </div>
      </DataPanel>
      <DataPanel
        title={
          inList?.title ||
          (current ? providerNames[current.provider] : "Caixa de entrada")
        }
      >
        <div className={s.thread}>
          {conversation && (
            <Button
              className={s.mobileBack}
              variant="ghost"
              onClick={() => onConversation("")}
            >
              Voltar às conversas
            </Button>
          )}
          {thread.error && <Alert tone="danger" title={thread.error} />}
          {!conversation && (
            <NothingHere
              icon={<MessageSquare />}
              title="Selecione uma conversa"
            />
          )}
          {conversation && !current && !thread.error && (
            <Skeleton lines={5} label="Carregando conversa" />
          )}
          {current && (
            <>
              <div className={s.controls}>
                <Badge tone="neutral">{providerNames[current.provider]}</Badge>
                {current.synthetic && (
                  <Badge tone="neutral">Simulação de teste</Badge>
                )}
                <Badge tone="neutral">
                  {statusNames[current.status] || current.status}
                </Badge>
                {current.customer_id && (
                  <Button
                    size="sm"
                    variant="secondary"
                    onClick={() => onProfile(current.customer_id!)}
                  >
                    Ver cliente
                  </Button>
                )}
                {config.manage && !current.customer_id && (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => setAssign(true)}
                  >
                    Atribuir conversa
                  </Button>
                )}
              </div>
              {(shown?.more || historyPages.length > 0) && (
                <div className={s.controls}>
                  <Button
                    variant="ghost"
                    disabled={!historyPages.length}
                    onClick={() =>
                      setHistory({
                        id: conversation,
                        pages: historyPages.slice(0, -1),
                      })
                    }
                  >
                    Mensagens mais recentes
                  </Button>
                  <Button
                    variant="ghost"
                    disabled={!shown?.more}
                    onClick={() => {
                      const first = shown?.messages[0];
                      if (first)
                        setHistory({
                          id: conversation,
                          pages: [
                            ...historyPages,
                            { before: first.at, before_id: first.id },
                          ],
                        });
                    }}
                  >
                    Mensagens anteriores
                  </Button>
                </div>
              )}
              {archive.loading && (
                <Skeleton lines={4} label="Carregando histórico" />
              )}
              {archive.error && <Alert tone="warning" title={archive.error} />}
              <div
                className={s.messages}
                ref={messages}
                aria-label="Histórico de mensagens"
              >
                {shown?.messages.map((message) => (
                  <article
                    className={s.message}
                    data-direction={message.direction}
                    key={message.id}
                  >
                    <p>{message.body}</p>
                    <span className={s.muted}>
                      {dateTime(message.at, config.timezone)} ·{" "}
                      {statusNames[message.status] || message.status}
                    </span>
                    <MessageCost message={message} />
                  </article>
                ))}
              </div>
              {channels.some(
                (channel) =>
                  channel.provider === current.provider && channel.available,
              ) ? (
                <Composer
                  key={current.id}
                  base={base}
                  thread={current}
                  config={config}
                  reload={reload}
                />
              ) : (
                <Badge tone="neutral">Em breve</Badge>
              )}
              {assign && (
                <AssignConversation
                  base={base}
                  config={config}
                  conversation={current}
                  reload={reload}
                  onClose={() => setAssign(false)}
                />
              )}
            </>
          )}
        </div>
      </DataPanel>
    </div>
  );
}
