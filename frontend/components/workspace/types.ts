export type Store = {
  id: string;
  name: string;
  slug: string;
  tenant_id: string;
  timezone: string;
  permissions: string[];
  disabled_purchase_permissions?: string[];
  modules: string[];
};
export type Account = {
  name: string;
  subject: string;
  platform_admin: boolean;
  stores: Store[];
};
export type Person = { subject: string; name: string; role: string };
export type Product = {
  id: string;
  name: string;
  category: string;
  description: string;
  price: number | null;
  stock: number | null;
  available?: boolean;
  reference?: string | null;
  variants?: string[];
  image?: string | null;
  image_uploaded?: boolean;
};
export type Shift = {
  id: string;
  subject: string;
  start: string;
  end: string;
  published: boolean;
  break_minutes: number;
  break_start?: string | null;
  version?: number;
};
export type Punch = {
  id: string;
  subject: string;
  kind: string;
  created_at: string;
};
export type Metrics = {
  revenue: number;
  ticket: number;
  pa: number;
  transactions: number;
  target: number;
  target_month?: string | null;
  daily: { date: string; value: number }[];
  sellers: { name: string; revenue: number; transactions: number }[];
  last_sync: string | null;
  stale: boolean;
};
export type Connection = {
  id: string;
  provider?: string;
  status: string;
  branch_id?: string;
  branch_name?: string | null;
  paused?: boolean;
  config?: { resources?: string[] };
  last_sync?: string | null;
};
export type Admin = {
  connections: Connection[];
  jobs: {
    id: string;
    status: string;
    attempts: number;
    rows: number;
    error: string | null;
  }[];
};
export const formatDate = (value: string, timeZone = "America/Sao_Paulo") =>
  new Intl.DateTimeFormat("pt-BR", {
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    timeZone,
  }).format(new Date(value));
export const dateValue = (value: Date) =>
  `${value.getFullYear()}-${String(value.getMonth() + 1).padStart(2, "0")}-${String(value.getDate()).padStart(2, "0")}`;

export const roleLabels: Record<string, string> = {
  owner: "Proprietário",
  manager: "Gerente",
  coordinator: "Coordenador",
  salesperson: "Vendedor",
  operations: "Operações",
  procurement: "Compras",
  finance: "Financeiro",
  marketing: "Marketing",
};
export type Member = Person & {
  id: string;
  store_id: string | null;
  active: boolean;
  erp_managed: boolean;
  permissions: string[];
  effective_permissions: string[];
};
export type PermissionsCatalog = {
  permissions: Record<string, string>;
  roles: Record<string, string[]>;
  grantable_roles: string[];
  grantable_permissions: string[];
  invitations_configured: boolean;
};
export type OpeningHours = { opening: string; closing: string };
export type AttendanceSchedule = {
  weekdays: Partial<Record<number, OpeningHours | null>>;
  exceptions: Record<string, OpeningHours | null>;
};
export type StoreDetails = {
  name: string;
  timezone: string;
  address: string;
  hours: string;
  whatsapp: string;
  instagram: string;
  trading_hours: [number, number] | null;
  attendance_schedule?: AttendanceSchedule;
};
export function can(
  store: Store | undefined,
  permission: string,
  allowSelf = false,
) {
  return Boolean(
    store?.permissions?.includes(permission) ||
    (allowSelf &&
      store?.permissions?.includes(permission.split(":")[0] + ":self")),
  );
}
export function localDateTime(value: string, timeZone: string) {
  const p = new Intl.DateTimeFormat("en-CA", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(new Date(value));
  const get = (key: string) => p.find((x) => x.type === key)?.value;
  return `${get("year")}-${get("month")}-${get("day")}T${get("hour")}:${get("minute")}`;
}

export type IntegrationProvider = {
  id: string;
  type: "erp" | "bank";
  name: string;
  logo_path: string;
  description: string;
  implemented: boolean;
  configured: boolean;
};
export type IntegrationStream = {
  id: string;
  resource: string;
  status: string;
  rows: number;
  last_success_at: string | null;
  next_retry_at?: string | null;
  error: string | null;
  quarantine_count: number;
  status_order: number;
};
export type IntegrationStreamSummary = IntegrationStream & {
  stream_count: number;
  completed_count: number;
  without_xml_count: number;
  pending_count: number;
  running_count: number;
  failed_count: number;
  warning_count: number;
};
export type WebhookTraffic = {
  received: number;
  accepted: number;
  rejected: number;
  ignored: number;
  since: string | null;
  last_attempt_at: string | null;
  last_accepted_at: string | null;
  last_rejected_at: string | null;
  last_rejection_code: string | null;
  last_rejection_status: number | null;
};
export type IntegrationWebhooks = {
  configured: boolean;
  traffic: WebhookTraffic;
  subscriptions: {
    id: string;
    event: string;
    status: string;
    error: string | null;
    last_received_at: string | null;
    traffic: WebhookTraffic;
    processing: {
      pending?: number;
      running?: number;
      failed?: number;
      last_processed_at?: string | null;
      oldest_pending_at?: string | null;
      next_retry_at?: string | null;
      error?: string | null;
    };
  }[];
  inbox: Record<string, number>;
};
