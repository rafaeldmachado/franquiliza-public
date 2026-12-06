export type Grade = [...attributes: string[], unit: string];
type Nullable = number | null;

export type Source = {
  id: string;
  label: string;
  as_of: string;
  stock: string | null;
  history_start: string | null;
  history_through: string | null;
};

export type Collection = {
  raw: string;
  family: string | null;
  year: number | null;
};
export type Context = {
  connection: string;
  as_of: string;
  season: string;
  comparable_collection: string;
  season_from: string;
  season_to: string;
  comparable_from: string;
  aliases: Record<string, string>;
};
export type Assumptions = {
  new_growth: number;
  returning_growth: number;
  anonymous_growth: number;
  frequency_growth: number;
  basket_growth: number;
  inflation: number;
  discount: Nullable;
  reserve: number;
  reuse: number;
  reuse_mode: "sku" | "model";
  buffer: number;
  deep_discount: number;
  promotions: { month: string; lift: number }[];
  budget: Nullable;
  sellability_weight: number;
  margin_weight: number;
  price_weight: number;
  variety_weight: number;
};
export type Candidate = {
  sku: string;
  compare_sku?: string | null;
  name?: string | null;
  model?: string | null;
  cost?: Nullable;
  price?: Nullable;
  maximum?: number;
};
export type Scenario = {
  context: Context;
  assumptions: Assumptions;
  candidates: Candidate[];
};
export type Cohort = {
  customers: Nullable;
  orders: number;
  pieces: number;
  frequency: Nullable;
  basket: Nullable;
  gross_unit: Nullable;
  priced_units: number;
  discount: Nullable;
  price_source: "cohort" | "exact_grade" | null;
  projected_customers: Nullable;
  projected_orders: number;
  projected_units: number;
  gross: Nullable;
  net: Nullable;
};
export type Cohorts = Record<
  "new" | "returning" | "indeterminate" | "anonymous",
  Cohort
>;
export type ForecastGrade = {
  grade: Grade;
  orders: number;
  historical: number;
  cohorts: Cohorts;
  pieces: number;
  gross: Nullable;
  net: Nullable;
  baseline: "blended_exact_grade" | "sparse_exact_grade" | "exact_grade";
  fit: { from: string; actual: number; predicted: number }[];
  rmse: Nullable;
  safety_units: number;
  buffer_basis: "rmse" | "scenario";
  stock: Nullable;
  usable: number;
  eligible_stock: number;
  carryover: {
    model: string;
    skus: string[];
    remaining: number;
    units: number;
  }[];
  target: number;
  gap: number;
  gap_retail: Nullable;
};
export type Ranked = {
  sku: string;
  name: string;
  grade: Grade;
  model: string;
  origin: "catalog" | "quote";
  similarity: "sku" | "manual" | "model" | "none";
  evidence: string[];
  comparable_units: number;
  comparable_orders: number;
  maximum: number;
  cost: Nullable;
  cost_source: "quote" | "reference" | null;
  price: Nullable;
  price_source: "quote" | "catalog" | "historical" | null;
  margin: Nullable;
  sellability_score: Nullable;
  margin_score: Nullable;
  price_score: Nullable;
  score: number;
  first_score: number;
  quantity: number;
};
export type Plan = {
  store: { id: string; name: string };
  scenario: Scenario;
  classification_source: string;
  forecast: {
    from: string;
    through: string;
    covered: boolean;
    cohorts: Cohorts;
    history_start: string | null;
    history_through: string | null;
    lookback_days: Nullable;
    required_lookback_days: number;
    identity_coverage: Nullable;
    priced_coverage: Nullable;
    pieces: Nullable;
    gross: Nullable;
    net: Nullable;
    periods: {
      from: string;
      through: string;
      covered: boolean;
      pieces: Nullable;
    }[];
    unlinked_returns: number;
    returned_units: number;
  };
  inventory: {
    stock_date: string | null;
    positions: number;
    reservations_unknown: number;
    unverified_consumption: boolean;
    months: {
      month: string;
      historical_month: string;
      covered: boolean;
      regular: number;
      deep_discount_history: number;
      event: number;
      regular_consumed: number;
      event_consumed: number;
    }[];
    target: number;
    usable: number;
    gap: number;
  };
  grades: ForecastGrade[];
  history: {
    labels: (Collection & { products: number; sales: number })[];
    count: number;
    rows: {
      month: string;
      collection: string;
      grade: Grade;
      model: string;
      skus: string[];
      pieces: number;
    }[];
  };
  selection: {
    rows: Ranked[];
    issues: { sku: string; message: string }[];
    suggestions: { sku: string; name: string; grade: Grade }[];
    suggestion_count: number;
  };
  fingerprint: string;
};

export type DraftSummary = {
  key: string;
  title: string;
  created_at: string;
  as_of: string;
  season: string;
  known_cost: number;
  unknown_cost_units: number;
  unallocated_units: number;
  units: number;
};
export type Draft = { summary: DraftSummary; plan: Plan; lines: Ranked[] };

export const defaults: Assumptions = {
  new_growth: 0,
  returning_growth: 0,
  anonymous_growth: 0,
  frequency_growth: 0,
  basket_growth: 0,
  inflation: 0,
  discount: null,
  reserve: 0,
  reuse: 50,
  reuse_mode: "model",
  buffer: 15,
  deep_discount: 30,
  promotions: [],
  budget: null,
  sellability_weight: 40,
  margin_weight: 25,
  price_weight: 10,
  variety_weight: 25,
};

export const fmt = (value: Nullable) =>
  value === null
    ? "—"
    : new Intl.NumberFormat("pt-BR", {
        maximumFractionDigits: 2,
      }).format(value);
export const brl = (value: Nullable) =>
  value === null
    ? "—"
    : new Intl.NumberFormat("pt-BR", {
        style: "currency",
        currency: "BRL",
      }).format(value);
export const percent = (value: Nullable) =>
  value === null
    ? "—"
    : new Intl.NumberFormat("pt-BR", {
        style: "percent",
        maximumFractionDigits: 1,
      }).format(value);
export const day = (iso: string | null) =>
  iso ? iso.slice(0, 10).split("-").reverse().join("/") : "—";
export const monthLabel = (iso: string) =>
  iso.slice(0, 7).split("-").reverse().join("/");
export const gradeLabel = (grade: Grade) => grade.join(" · ");
