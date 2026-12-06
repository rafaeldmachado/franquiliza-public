import type { Product } from "@/components/workspace/types";

export function isPublicProductImage(url: string | null | undefined): url is string {
  return Boolean(url && /^(https:\/\/|\/api\/v1\/public\/(?:stores|brands)\/)/.test(url));
}

export const storefrontFonts = {
  inter: { label: "Inter", family: '"Inter Variable", sans-serif' },
  geist: { label: "Geist", family: '"Geist Variable", sans-serif' },
  serif: { label: "Georgia", family: "Georgia, serif" },
  arial: { label: "Arial", family: "Arial, Helvetica, sans-serif" },
};

export type StorefrontTheme = {
  logo_url: string | null;
  banner_url: string | null;
  background: string;
  surface: string;
  foreground: string;
  accent: string;
  body_font: keyof typeof storefrontFonts;
  heading_font: keyof typeof storefrontFonts;
  body_font_size?: number;
  heading_font_size?: number;
  announcement?: string;
  catalog_heading?: string;
  catalog_emphasis?: string;
  header_alignment: "left" | "center";
  catalog_style?: "standard" | "editorial";
  product_columns: 2 | 3 | 4;
};

export const defaultTheme: StorefrontTheme = {
  logo_url: null,
  banner_url: null,
  background: "#FAFAFA",
  surface: "#FFFFFF",
  foreground: "#222222",
  accent: "#205541",
  body_font: "inter",
  heading_font: "geist",
  header_alignment: "left",
  catalog_style: "standard",
  product_columns: 3,
};

export const storefrontCopyLimit = 120;
export const storefrontFontSizes = {
  body_font_size: { default: 14, min: 12, max: 20 },
  heading_font_size: { default: 36, min: 26, max: 56 },
};

export type StorefrontCopy = { announcement: string; catalog_intro: string };

export type BrandChoice = { id: string; name: string };

export type CatalogNormalization = {
  category_source: string;
  field_rules?: Record<string, {
    rules?: { label: string; contains?: string[]; equals?: string[] }[];
    fallback?: string | null;
    format?: "lowercase" | "uppercase" | "age_in_months" | null;
  }>;
  replacements?: { source: string; label: string }[];
};

export type StorefrontBrand = BrandChoice & {
  theme: StorefrontTheme;
  catalog_normalization?: CatalogNormalization;
  catalog_behavior?: Record<string, unknown>;
  asset_prefix: string;
  version: number;
};

export type StorefrontSettings = {
  brand_id: string | null;
  brands: BrandChoice[];
  asset_prefix: string;
  copy?: StorefrontCopy;
};

export type FilterGroup = { label: string; values: string[] };

export type FacetOption = {
  value: string;
  label: string;
  group?: string | null;
  base_value?: string;
  analytics_ref?: string;
};

export type CatalogPresentation = {
  primary_filter: string | null;
  secondary_filters: string[];
  quick_add: string | null;
  multi_select: string[];
  multi_select_labels: Record<string, string>;
  filter_groups?: Record<string, FilterGroup[]>;
  filter_group_fields?: Record<string, string>;
  remembered_filter: string | null;
  retention_months: number;
  legacy_storage_namespace: string | null;
};

export type CatalogProduct = Product & {
  images?: string[];
  photo_priority?: Record<string, number>;
  videos?: string[];
  facets?: Record<string, string[]>;
  remembered_values?: string[];
  group_id?: string | null;
  sku_add?: boolean;
  original_price?: number | null;
  variant_summary?: string;
  analytics_ref?: string;
};

export type StorefrontPage = {
  products: CatalogProduct[];
  next_page: number | null;
  facet_options: Record<string, FacetOption[]>;
};

export type PublicStore = StorefrontPage & {
  slug: string;
  name: string;
  brand: { name: string; theme: StorefrontTheme } | null;
  copy?: StorefrontCopy;
  details: {
    address: string;
    hours: string;
    whatsapp: string;
    instagram: string;
  };
  presentation: CatalogPresentation;
  field_labels: Record<string, string>;
  greeting: string;
  show_prices?: boolean;
  analytics?: boolean;
};

export function storefrontPath(slug: string) {
  return "/lojas/" + encodeURIComponent(slug);
}
