import { api } from "@/lib/api";

export type Product = {
  product_id: string;
  name: string;
  code: string;
  unit: string;
};
export type QuantityStatus =
  | "pending"
  | "short"
  | "excess"
  | "match"
  | "unverified";
export type EvidenceStatus = "match" | "mismatch" | "unverified";
export type ParcelStatus = "counted" | "flagged" | "accepted" | "rejected";
export type Count = Product & { quantity: string };
export type OrderRow = Product & {
  ordered: string;
  billed: string;
  counted: string;
  accepted: string;
  pending: string;
  billing_status: QuantityStatus;
  fulfillment_status: QuantityStatus;
};
export type InvoiceRow = Product & {
  billed: string;
  counted: string;
  accepted: string;
  count_status: QuantityStatus;
  acceptance_status: QuantityStatus;
};
export type InvoiceItem = {
  line: string;
  code: string;
  name: string;
  unit: string;
  quantity: string;
  barcode: string | null;
  mapping: (Product & { factor: string }) | null;
  mapping_issue: "ambiguous" | "unit" | "unmapped" | null;
};
export type Parcel = {
  id: string;
  label: string;
  status: ParcelStatus;
  reason: string;
  version: number;
  items: Count[];
};
export type Agreed = {
  due: string | null;
  days: number | null;
  amount: string | null;
};
export type Terms = { total: string | null; installments: Agreed[] };
export type Invoice = {
  id: string;
  key: string;
  number: string;
  issued: string | null;
  closed: boolean;
  items: InvoiceItem[];
  parcels: Parcel[];
  rows: InvoiceRow[];
  posting: {
    status: EvidenceStatus;
    reason: string | null;
    receipt?: { external_id: string; date: string | null; observed_at: string };
    rows: (Product & {
      posted: string;
      accepted: string;
      status: EvidenceStatus;
    })[];
  };
  total?: string | null;
  installments?: {
    number: string | null;
    due: string | null;
    amount: string | null;
  }[];
  terms?: Terms | null;
  payment?: { status: EvidenceStatus; issues: string[] };
};
export type OrderSummary = {
  id: string;
  reference: string;
  origin: "varejonline" | "spreadsheet";
  closed: boolean;
};
export type OrderDetail = OrderSummary & {
  connection_id: string;
  rows: OrderRow[];
  invoices: Invoice[];
  unmapped_count: number;
};
export type Source = {
  id: string;
  branch: string;
  status: string;
  last_sync: string | null;
};
export type SourceOrder = {
  id: string;
  external_id: string;
  number: string;
  date: string | null;
  status: string | null;
  supplier: string | null;
};
export type SheetPreview = {
  sheets: string[];
  headers: (string | null)[];
  sample: (string | null)[][];
  items: (Count & { row: number })[];
  issues: { row?: number; message: string }[];
};
export type Run = (
  path: string,
  body: unknown,
  method?: string,
) => Promise<boolean>;

export const codeTypes = [
  { value: "sku", label: "Código interno ou de sistema" },
  { value: "barcode", label: "Código de barras" },
  { value: "external_id", label: "ID do produto no ERP" },
];

export function upload(path: string, file: File, type: string) {
  return api(path, {
    method: "POST",
    body: file,
    headers: { "Content-Type": type },
  });
}

export const quantity = (value: string) => value.replace(".", ",");
export const productKey = (row: Product) =>
  JSON.stringify([row.product_id, row.unit]);
export const shortDate = (value: string | null) =>
  value ? value.split("-").reverse().join("/") : "—";
