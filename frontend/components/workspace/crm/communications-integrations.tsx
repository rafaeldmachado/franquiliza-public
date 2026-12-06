"use client";

import Script from "next/script";
import { useEffect, useRef, useState } from "react";
import { Alert } from "@/components/arc/alert/alert";
import { Badge } from "@/components/arc/badge/badge";
import { Button } from "@/components/arc/button/button";
import { Input } from "@/components/arc/input/input";
import { Select } from "@/components/arc/select/select";
import { Textarea } from "@/components/arc/textarea/textarea";
import { DataPanel } from "@/components/system/blocks";
import { Card } from "@/components/arc/card/card";
import { Instagram, MessageCircle, MessageSquare, QrCode } from "lucide-react";
import { LoadState } from "@/components/workspace/ui";
import {
  IntegrationGroup,
  UnavailableIntegration,
} from "@/components/workspace/integration-catalog";
import type { Store } from "@/components/workspace/types";
import { useMutation, useResource } from "@/hooks/use-resource";
import { api } from "@/lib/api";
import {
  type Channel,
  categoryNames,
  dateTime,
  statusNames,
  money,
} from "./crm-types";
import s from "./crm.module.css";
import { TemplateSearch, useTemplatePages } from "./crm-templates";

const providerTitles = { meta: "WhatsApp Business", waha: "WhatsApp via QR" };

export function CommunicationsIntegrations({ store }: { store: Store }) {
  const base = `/stores/${store.id}/crm`;
  const channels = useResource<Channel[]>(`${base}/channels`);
  return (
    <IntegrationGroup title="Comunicações">
      <LoadState
        error={channels.error}
        loading={!channels.data && channels.loading}
        retry={channels.reload}
      >
        {channels.data?.map((channel) => (
          <ProviderCard
            key={channel.provider}
            base={base}
            channel={channel}
            store={store}
            refresh={channels.reload}
          />
        ))}
      </LoadState>
      <UnavailableIntegration
        title="SMS"
        icon={<MessageSquare aria-hidden />}
      />
      <UnavailableIntegration
        title="Instagram"
        icon={<Instagram aria-hidden />}
      />
    </IntegrationGroup>
  );
}

function ProviderCard({
  base,
  channel,
  store,
  refresh,
}: {
  base: string;
  channel: Channel;
  store: Store;
  refresh: () => Promise<void>;
}) {
  const [disconnect, setDisconnect] = useState(false);
  const [showQr, setShowQr] = useState(false);
  const [settings, setSettings] = useState(false);
  const meta = channel.provider === "meta";
  const connected = channel.status === "connected";
  const active = channel.status !== "disconnected";
  const channelPath = `${base}/channels/${channel.provider}`;
  const mutation = useMutation(refresh);
  const pairing = !meta && channel.available && showQr && !connected && active;
  useEffect(() => {
    if (!pairing || !channel.pair_until) return;
    const expiry = setTimeout(
      () => setShowQr(false),
      Math.max(0, Date.parse(channel.pair_until) - Date.now()),
    );
    const timer = setInterval(() => void refresh(), 6000);
    return () => {
      clearInterval(timer);
      clearTimeout(expiry);
    };
  }, [pairing, channel.pair_until, refresh]);
  const qr = useResource<{ image: string; valid_until: string }>(
    pairing ? `${channelPath}/qr` : null,
    6000,
  );
  const icon = meta ? <MessageCircle aria-hidden /> : <QrCode aria-hidden />;
  const title = providerTitles[channel.provider];
  if (!channel.available)
    return <UnavailableIntegration title={title} icon={icon} />;
  return (
    <Card
      title={title}
      titlePrefix={icon}
      description={
        meta
          ? "API oficial da Meta, com modelos aprovados."
          : "Pareamento opcional via WAHA. Envie texto e acompanhe as confirmações disponíveis."
      }
      meta={
        <Badge tone={connected ? "success" : active ? "warning" : "neutral"}>
          {statusNames[channel.status] || "Status desconhecido"}
        </Badge>
      }
    >
      <div className={s.flow}>
        <div className={s.controls}>
          {channel.synthetic && (
            <Badge tone="neutral">Simulação de teste</Badge>
          )}
          {channel.number && <span>{channel.number}</span>}
          {channel.expires_at && (
            <span className={s.muted}>
              Credencial até {dateTime(channel.expires_at, store.timezone)}
            </span>
          )}
        </div>
        {meta ? (
          <MetaSetup base={base} refresh={refresh} />
        ) : (
          <Button
            variant="secondary"
            loading={mutation.pending}
            onClick={async () => {
              if (await mutation.execute(`${channelPath}/pair`))
                setShowQr(true);
            }}
          >
            {connected ? "Renovar pareamento" : "Iniciar pareamento"}
          </Button>
        )}
        {pairing && qr.data && (
          <>
            {/* Authenticated response with the short-lived pairing image. */}
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img
              className={s.qr}
              src={`data:image/png;base64,${qr.data.image}`}
              alt="QR de pareamento do WhatsApp"
            />
            <span className={s.muted}>
              Pareamento até {dateTime(qr.data.valid_until, store.timezone)}
            </span>
          </>
        )}
        {qr.error && <Alert tone="warning" title={qr.error} />}
        {channel.id && active && (
          <div className={s.controls}>
            <Button
              variant="secondary"
              loading={mutation.pending}
              onClick={() => void mutation.execute(`${channelPath}/status`)}
            >
              Verificar conexão
            </Button>
            {disconnect ? (
              <>
                <Button
                  variant="danger"
                  loading={mutation.pending}
                  onClick={async () => {
                    if (await mutation.execute(`${channelPath}/disconnect`)) {
                      setDisconnect(false);
                      setShowQr(false);
                    }
                  }}
                >
                  Confirmar desconexão
                </Button>
                <Button variant="ghost" onClick={() => setDisconnect(false)}>
                  Cancelar
                </Button>
              </>
            ) : (
              <Button variant="ghost" onClick={() => setDisconnect(true)}>
                Desconectar
              </Button>
            )}
          </div>
        )}
        {mutation.error && <Alert tone="danger" title={mutation.error} />}
        {meta && (connected || channel.billing_manage) && (
          <Button
            variant="secondary"
            aria-expanded={settings}
            onClick={() => setSettings(!settings)}
          >
            Modelos e uso da Meta
          </Button>
        )}
        {meta && settings && (
          <>
            {connected && <TemplateManager base={base} />}
            {channel.billing_manage && (
              <UsagePanel base={base} store={store} meta={channel} />
            )}
          </>
        )}
      </div>
    </Card>
  );
}

type FB = {
  init: (options: {
    appId: string;
    version: string;
    autoLogAppEvents: boolean;
    xfbml: boolean;
  }) => void;
  login: (
    callback: (value?: { authResponse?: { code?: string } }) => void,
    options: {
      config_id: string;
      response_type: "code";
      override_default_response_type: boolean;
      extras: { setup: object };
    },
  ) => void;
};
type Signup = {
  nonce: string;
  app_id: string;
  version: string;
  config_id: string;
};
const fb = () => (window as typeof window & { FB?: FB }).FB;

function MetaSetup({
  base,
  refresh,
}: {
  base: string;
  refresh: () => Promise<void>;
}) {
  const [configuration, setConfiguration] = useState<Signup>();
  const [sdkReady, setSdkReady] = useState(false);
  const [pin, setPin] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const clear = useRef<(() => void) | null>(null);
  useEffect(() => () => clear.current?.(), []);
  async function initialize() {
    setBusy(true);
    setError("");
    try {
      setConfiguration(
        await api(`${base}/channels/meta/signup`, { method: "POST" }),
      );
      setSdkReady(!!fb());
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function launch() {
    const sdk = fb();
    if (!configuration || !sdk) return;
    const signup = configuration;
    sdk.init({
      appId: signup.app_id,
      version: signup.version,
      autoLogAppEvents: false,
      xfbml: false,
    });
    setError("");
    setBusy(true);
    let code: string | undefined;
    let binding: { account_id: string; phone_id: string } | undefined;
    let stopped = false;
    const timer = setTimeout(
      () => fail("Sessão expirada. Inicie uma nova conexão."),
      15 * 60 * 1000,
    );
    function cleanup() {
      stopped = true;
      window.removeEventListener("message", listener);
      clearTimeout(timer);
      clear.current = null;
    }
    function fail(message: string) {
      if (stopped) return;
      cleanup();
      setBusy(false);
      setError(message);
    }
    function finish() {
      if (!code || !binding || stopped) return;
      cleanup();
      void (async () => {
        try {
          await api(`${base}/channels/meta/finish`, {
            method: "POST",
            body: JSON.stringify({
              nonce: signup.nonce,
              code,
              ...binding,
              ...(pin ? { pin } : {}),
            }),
          });
          setPin("");
          setConfiguration(undefined);
          await refresh();
        } catch (e) {
          setConfiguration(undefined);
          setError((e as Error).message);
        } finally {
          setBusy(false);
        }
      })();
    }
    function listener(event: MessageEvent) {
      if (
        ![
          "https://www.facebook.com",
          "https://web.facebook.com",
          "https://business.facebook.com",
        ].includes(event.origin)
      )
        return;
      let payload;
      try {
        payload = JSON.parse(event.data);
      } catch {
        return;
      }
      if (payload?.type !== "WA_EMBEDDED_SIGNUP") return;
      if (payload.event === "FINISH") {
        if (
          typeof payload.data?.waba_id === "string" &&
          typeof payload.data?.phone_number_id === "string"
        ) {
          binding = {
            account_id: payload.data.waba_id,
            phone_id: payload.data.phone_number_id,
          };
          finish();
        }
      } else if (payload.event === "CANCEL" || payload.event === "ERROR") {
        fail("A Meta encerrou o fluxo de conexão. Tente novamente.");
      }
    }
    clear.current = cleanup;
    window.addEventListener("message", listener);
    try {
      sdk.login(
        (value) => {
          if (stopped) return;
          code = value?.authResponse?.code;
          if (!code) fail("A conexão foi encerrada antes de concluir.");
          else finish();
        },
        {
          config_id: signup.config_id,
          response_type: "code",
          override_default_response_type: true,
          extras: { setup: {} },
        },
      );
    } catch {
      fail("A Meta não abriu a janela de conexão.");
    }
  }
  return (
    <div className={s.flow}>
      {!configuration ? (
        <Button
          variant="secondary"
          loading={busy}
          onClick={() => void initialize()}
        >
          Preparar conexão ou renovação
        </Button>
      ) : (
        <>
          <Script
            src="https://connect.facebook.net/pt_BR/sdk.js"
            onReady={() => setSdkReady(true)}
            onError={() => setError("O SDK da Meta não carregou.")}
          />
          <Input
            label="PIN de registro Meta (se o número ainda não foi registrado)"
            value={pin}
            type="password"
            inputMode="numeric"
            autoComplete="off"
            maxLength={6}
            onChange={(event) => setPin(event.target.value)}
          />
          <Button
            loading={busy}
            disabled={!sdkReady || (!!pin && !/^\d{6}$/.test(pin))}
            onClick={launch}
          >
            Abrir cadastro na Meta
          </Button>
          {busy && (
            <Button
              variant="ghost"
              onClick={() => {
                clear.current?.();
                setBusy(false);
              }}
            >
              Cancelar conexão
            </Button>
          )}
        </>
      )}
      {error && <Alert tone="danger" title={error} />}
    </div>
  );
}

function TemplateManager({ base }: { base: string }) {
  const result = useTemplatePages(`${base}/templates`);
  const mutation = useMutation(result.reload);
  const [name, setName] = useState("");
  const [language, setLanguage] = useState("pt_BR");
  const [category, setCategory] = useState("MARKETING");
  const [body, setBody] = useState("");
  const [examples, setExamples] = useState("");
  const [show, setShow] = useState(false);
  const statuses: Record<string, string> = {
    APPROVED: "Aprovado",
    REJECTED: "Recusado",
    PENDING: "Em análise",
    PAUSED: "Pausado",
    DISABLED: "Desativado",
  };
  async function save() {
    if (
      await mutation.execute(`${base}/templates`, {
        name,
        language,
        category,
        body,
        examples: examples.trim() ? examples.trim().split("\n") : [],
      })
    ) {
      setName("");
      setBody("");
      setExamples("");
      setShow(false);
    }
  }
  return (
    <DataPanel title="Modelos oficiais">
      <div className={s.flow}>
        <TemplateSearch pages={result} />
        {result.error && <Alert tone="danger" title={result.error} />}
        {!!result.data?.items.length && (
          <ul className={s.list}>
            {result.data.items.map((item) => (
              <li key={`${item.name}:${item.language}`}>
                <strong>
                  {item.name} · {item.language}
                </strong>
                <span>
                  {categoryNames[item.category] || item.category} ·{" "}
                  {statuses[item.status] || item.status}
                </span>
                {!item.supported && (
                  <span className={s.muted}>
                    Componente indisponível no compositor
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
        {mutation.saved && (
          <span role="status">Modelo enviado para avaliação.</span>
        )}
        {mutation.error && <Alert tone="danger" title={mutation.error} />}
        {show ? (
          <>
            <Input
              label="Nome do modelo"
              value={name}
              onChange={(event) => setName(event.target.value)}
              description="Use letras minúsculas, números e sublinhados."
            />
            <Input
              label="Idioma da Meta"
              value={language}
              onChange={(event) => setLanguage(event.target.value)}
            />
            <Select
              label="Categoria"
              value={category}
              onValueChange={setCategory}
              options={[
                { value: "MARKETING", label: "Marketing" },
                { value: "UTILITY", label: "Utilidade" },
              ]}
            />
            <Textarea
              label="Texto do modelo"
              value={body}
              maxLength={1024}
              rows={3}
              description="Use {{1}}, {{2}} para campos editáveis."
              onChange={(event) => setBody(event.target.value)}
            />
            <Textarea
              label="Exemplos de variáveis (um por linha)"
              value={examples}
              onChange={(event) => setExamples(event.target.value)}
              rows={2}
            />
            <div className={s.controls}>
              <Button
                loading={mutation.pending}
                disabled={!name || !body}
                onClick={() => void save()}
              >
                Enviar à Meta
              </Button>
              <Button variant="ghost" onClick={() => setShow(false)}>
                Cancelar
              </Button>
            </div>
          </>
        ) : (
          <Button variant="secondary" onClick={() => setShow(true)}>
            Criar modelo
          </Button>
        )}
      </div>
    </DataPanel>
  );
}

type Usage = {
  attempts_utc: Record<string, number>;
  delivery: {
    category: string;
    currency: string;
    status: string;
    billing_owner: string;
    messages: number;
    unpriced: number;
    estimate: string | null;
    fees: string | null;
  }[];
  provider_totals: { as_of: string }[];
};
function UsagePanel({
  base,
  store,
  meta,
}: {
  base: string;
  store: Store;
  meta?: Channel;
}) {
  const [month, setMonth] = useState(new Date().toISOString().slice(0, 7));
  const [owner, setOwner] = useState("unknown");
  const [currency, setCurrency] = useState("BRL");
  const [zone, setZone] = useState(store.timezone);
  const [tier, setTier] = useState("");
  const [fee, setFee] = useState("");
  const [configure, setConfigure] = useState(false);
  const usage = useResource<Usage>(
    month ? `/tenants/${store.tenant_id}/usage/meta?period=${month}` : null,
  );
  const mutation = useMutation(usage.reload);
  const labels: Record<string, string> = {
    pending: "Pendentes",
    delivered: "Entregues",
    rejected: "Recusadas",
    failed: "Falhas",
    uncertain: "Sem confirmação",
    delivery_without_billing_timezone: "Entregas sem fuso de faturamento",
  };
  if (!usage.data) return null;
  function save() {
    const rate_tier = Object.fromEntries(
      tier
        .split(",")
        .map((value) => value.trim().split("="))
        .filter(([category, value]) => category && value),
    );
    void mutation.execute(
      `${base}/usage/meta/settings`,
      {
        billing_owner: owner,
        billing_currency: currency,
        billing_timezone: zone,
        rate_tier,
        provider_fee: fee || null,
      },
      "PUT",
    );
  }
  return (
    <DataPanel
      title="Uso da Meta na rede"
      detail="Estimativas e totais do provedor em registros separados"
    >
      <div className={s.flow}>
        <Input
          label="Mês de faturamento"
          type="month"
          value={month}
          onChange={(event) => setMonth(event.target.value)}
        />
        <div className={s.controls}>
          {Object.entries(usage.data.attempts_utc).map(([label, count]) => (
            <Badge key={label} tone="neutral">
              {labels[label] || label} · {count}
            </Badge>
          ))}
        </div>
        <ul className={s.list}>
          {usage.data.delivery.map((item) => (
            <li
              key={`${item.category}:${item.status}:${item.currency}:${item.billing_owner}`}
            >
              <strong>
                {categoryNames[item.category] || item.category} ·{" "}
                {item.messages} mensagens ·{" "}
                {
                  (
                    {
                      free: "Isentas",
                      billable: "Cobradas pela Meta",
                      unknown: "Cobrança desconhecida",
                    } as Record<string, string>
                  )[item.status]
                }
              </strong>
              {item.billing_owner === "tenant" && (
                <span>Pagamento direto pela rede</span>
              )}
              {item.estimate && (
                <span>
                  Estimativa Meta {money(item.estimate, item.currency)}
                </span>
              )}
              {item.fees && (
                <span>Taxas informadas {money(item.fees, item.currency)}</span>
              )}
              {!!item.unpriced && (
                <span>{item.unpriced} sem valor disponível</span>
              )}
            </li>
          ))}
        </ul>
        <span>
          {usage.data.provider_totals.length
            ? "Totais confirmados disponíveis na exportação."
            : "Totais da Meta indisponíveis para o período."}
        </span>
        <div className={s.controls}>
          <Button
            variant="secondary"
            onClick={() => {
              const url = URL.createObjectURL(
                new Blob([JSON.stringify(usage.data, null, 2)], {
                  type: "application/json",
                }),
              );
              const link = document.createElement("a");
              link.href = url;
              link.download = `uso-meta-${month}.json`;
              link.click();
              setTimeout(() => URL.revokeObjectURL(url), 1000);
            }}
          >
            Exportar JSON
          </Button>
          {meta?.status === "connected" && (
            <Button
              variant="secondary"
              loading={mutation.pending}
              onClick={() =>
                void mutation.execute(
                  `${base}/usage/meta/reconcile?period=${month}`,
                )
              }
            >
              Consultar totais da Meta
            </Button>
          )}
          {meta?.id && (
            <Button variant="ghost" onClick={() => setConfigure(!configure)}>
              Configurar faturamento
            </Button>
          )}
        </div>
        {configure && (
          <>
            <Select
              label="Quem paga à Meta"
              value={owner}
              onValueChange={setOwner}
              options={[
                { value: "unknown", label: "Desconhecido" },
                { value: "tenant", label: "Rede, direto à Meta" },
                { value: "franquiliza", label: "Franquiliza" },
              ]}
            />
            <div className={s.controls}>
              <Input
                label="Moeda da conta"
                value={currency}
                maxLength={3}
                onChange={(event) =>
                  setCurrency(event.target.value.toUpperCase())
                }
              />
              <Input
                label="Fuso da conta"
                value={zone}
                onChange={(event) => setZone(event.target.value)}
              />
              <Input
                label="Taxa do provedor por entrega (opcional)"
                value={fee}
                onChange={(event) => setFee(event.target.value)}
              />
              <Input
                label="Faixas (categoria=faixa, separadas por vírgula)"
                value={tier}
                onChange={(event) => setTier(event.target.value)}
              />
            </div>
            <Button loading={mutation.pending} onClick={save}>
              Salvar faturamento
            </Button>
          </>
        )}
        {mutation.error && <Alert tone="danger" title={mutation.error} />}
        {mutation.saved && <span role="status">Dados de uso atualizados.</span>}
      </div>
    </DataPanel>
  );
}
