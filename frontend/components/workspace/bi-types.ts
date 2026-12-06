export type BiFormat =
  | "money"
  | "number"
  | "integer"
  | "percent"
  | "date"
  | "text"
  | "boolean"
  | "datetime";
export type BiTopic = {
  id: string;
  label: string;
  description: string;
  scope: "store" | "self";
};
export type BiCatalog = {
  primary_source: string | null;
  topics: BiTopic[];
  sources: {
    id: string;
    name: string;
    provider: string;
    status: string;
    fixture?: {
      start: string;
      end: string;
      as_of: string;
      inventory_observed_at?: string;
    } | null;
  }[];
  capabilities: {
    costs: boolean;
    margins: boolean;
    customer_identity: boolean;
    customer_write?: boolean;
    store_sales: boolean;
    portfolio?: boolean;
  };
};
export type BiMetric = {
  id: string;
  label: string;
  value: string | number | null;
  format: BiFormat;
  context: string;
  previous: string | number | null;
  change: string | number | null;
  observed_at?: string | null;
  tone?: "neutral" | "positive" | "warning" | "negative";
  signal?: string;
};
export type BiChart = {
  id: string;
  title: string;
  description: string;
  format: BiFormat;
  kind?: "line" | "stacked-bar" | "grouped-bar" | "histogram";
  x_format?: string;
  projected?: boolean;
  empty_reason?: string | null;
  alternate?: {
    format?: BiFormat;
    series: { key: string; label: string; connect_nulls?: boolean }[];
  };
  series: { key: string; label: string; connect_nulls?: boolean }[];
  points: {
    key: string;
    label: string;
    values: Record<string, string | number | null>;
  }[];
};
export type BiTable = {
  id: string;
  title: string;
  description: string;
  columns: { key: string; label: string; format: BiFormat }[];
  rows: Record<string, unknown>[];
  next_offset: number | null;
};
export type BiGauge = {
  id: string;
  title: string;
  value: string | number | null;
  reference: string | number | null;
  benchmark?: string | number | null;
  context: string;
  format: BiFormat;
};
export type BiReport = {
  layout?: string;
  gauges?: BiGauge[];
  customer_view?: string;
  base_count?: number;
  known_cohort?: {
    known: number;
    returned: number;
    new: number;
    retention: number | null;
  };
  stock_health?: {
    observed: string | null;
    buckets: Record<string, string | number>;
  };
  sellers?: { id: string; name: string; active: boolean }[];
  metrics: BiMetric[];
  charts: BiChart[];
  tables: BiTable[];
  notes: string[];
  actions: { topic: string; label: string; description: string }[];
  dimensions?: { id: string; label: string }[];
  units?: string[];
  meta: {
    fixture?: boolean;
    reference_at?: string | null;
    topic: string;
    start: string;
    end: string;
    currency: string;
    timezone: string;
    snapshot_at: string | null;
    source_success_at: string | null;
    stale: boolean;
    partial: boolean;
    revenue_basis: string;
    scope: "store" | "self" | "portfolio";
    connection_id: string | null;
  };
};
