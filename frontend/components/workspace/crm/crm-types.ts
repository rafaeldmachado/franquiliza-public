export type Customer = {
  id: string;
  name: string;
  assignee: string | null;
  assignee_name: string | null;
  first_purchase: string | null;
  last_purchase: string | null;
  recency_days: number | null;
  interval_days: number | null;
  period_visits: number;
  visits: number;
  orders: number;
  spend: number | null;
  discount: number | null;
  discount_records: number;
};
export type CustomerMap = {
  clock: string;
  start: string;
  end: string;
  total: number | null;
  source: string | null;
  synced_at: string | null;
  chart: { segment: string; customers: number }[];
  items: Customer[];
  more: boolean;
};
export type CustomerDetail = {
  customer: Customer;
  start: string;
  end: string;
  net_spend: number | null;
  returned: number | null;
  unknown_returns: number;
  return_count: number;
  timeline_total: number;
  consent: boolean;
  opt_out: boolean;
  phones: string[];
  erp_birth_date: string | null;
  traits: Record<string, { label: string; units: number }[]>;
  trait_labels: Record<string, string>;
} & PurchasePage;

export type PurchasePage = {
  timeline_more: boolean;
  timeline: {
    id: string;
    day: string;
    kind: "sale" | "return";
    amount: number | null;
    discount: number | null;
    discount_rate: number | null;
    lines_more: boolean;
    lines: {
      description: string | null;
      quantity: number;
      total: number | null;
      discount: number | null;
      traits: Record<string, string>;
    }[];
  }[];
};
export type Policy = {
  start_hour: number;
  end_hour: number;
  work_days: number[];
  minimum_gap_days: number;
  promotional_30_days: number;
  daily_cap: number;
  weekly_cap: number;
  cold_start: number;
};
export type Configuration = {
  subject: string;
  manage: boolean;
  team: Record<string, string>;
  policy: Policy;
  timezone: string;
  enrichment: boolean;
  enrichment_available: boolean;
  draft_enabled: boolean;
  draft_configured: boolean;
  draft_available: boolean;
};
export type Provider = "meta" | "waha";
export type Channel = {
  id: string | null;
  provider: Provider;
  status: string;
  synthetic: boolean;
  number: string | null;
  expires_at: string | null;
  pair_until: string | null;
  available: boolean;
  billing_manage: boolean;
};
export type Conversation = {
  id: string;
  customer_id: string | null;
  title: string;
  provider: Provider;
  status: string;
  synthetic: boolean;
  assignee: string | null;
  last_at: string;
  last_inbound: string | null;
  last_reply: string | null;
  service_until: string | null;
};
export type Template = {
  name: string;
  language: string;
  category: string;
  status: string;
  body: string;
  params: number;
  supported: boolean;
};
export type Rate = {
  amount: string;
  currency: string;
  effective_on: string;
  source: string;
  tier: string;
  version: string;
  market: string;
};
export type Message = {
  id: string;
  direction: "inbound" | "outbound";
  body: string;
  at: string;
  status: string;
  details: {
    error?: string;
    category?: string;
    estimate?: Rate;
    provider_fee?: string;
    billing_currency?: string;
    usage?: {
      status: string;
      category?: string;
      rate?: Rate;
      meta_actual?: string;
      meta_estimate?: string;
      currency?: string;
    };
  };
};
export const segmentNames: Record<string, string> = {
  all: "Todos os segmentos",
  unknown: "Sem compra observada",
  single: "Uma visita",
  repeat: "Clientes recorrentes",
};
export const providerNames = {
  meta: "WhatsApp oficial · Meta",
  waha: "WAHA · QR não oficial",
};
export const statusNames: Record<string, string> = {
  connected: "Conectado",
  disconnected: "Desconectado",
  expired: "Credencial expirada",
  pairing: "Aguardando QR",
  reconnect: "Reconexão necessária",
  starting: "Iniciando",
  unknown: "Desconhecido",
  received: "Recebida",
  sending: "Em processamento",
  accepted: "Aceita pelo provedor",
  sent: "Enviada",
  delivered: "Entregue",
  read: "Lida",
  failed: "Falhou",
  rejected: "Recusada",
  uncertain: "Envio sem confirmação",
};
export const categoryNames: Record<string, string> = {
  service: "Serviço",
  utility: "Utilidade",
  marketing: "Marketing",
};
export const formatDate = (day: string | null) =>
  day ? day.slice(0, 10).split("-").reverse().join("/") : "—";
export const dateTime = (timestamp: string, zone: string) =>
  new Intl.DateTimeFormat("pt-BR", {
    dateStyle: "short",
    timeStyle: "short",
    timeZone: zone,
  }).format(new Date(timestamp));
export function money(value: number | string | null, currency = "BRL") {
  return value == null
    ? "Não informado"
    : new Intl.NumberFormat("pt-BR", {
        style: "currency",
        currency,
        maximumFractionDigits: 8,
      }).format(Number(value));
}
