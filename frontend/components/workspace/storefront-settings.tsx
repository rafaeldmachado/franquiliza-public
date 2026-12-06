"use client";

import { useState } from "react";
import { Button } from "@/components/arc/button/button";
import { Input } from "@/components/arc/input/input";
import { Textarea } from "@/components/arc/textarea/textarea";
import { Select } from "@/components/arc/select/select";
import { useMutation, useResource } from "@/hooks/use-resource";
import {
  type BrandChoice,
  type CatalogNormalization,
  type StorefrontBrand,
  type StorefrontCopy,
  type StorefrontSettings,
  type StorefrontTheme,
  defaultTheme,
  storefrontCopyLimit,
  storefrontFontSizes,
  storefrontFonts,
  storefrontPath,
} from "@/lib/storefront";
import { LoadState, SaveState, Section, ExternalAction } from "./ui";
import { type Store, can } from "./types";
import { CatalogPresentationSettings } from "./catalog-presentation-settings";
import s from "./workspace.module.css";

const noBrand = "_default";
const brandOptions = (brands: BrandChoice[]) => [
  { value: noBrand, label: "Padrão Franquiliza" },
  ...brands.map((brand) => ({ value: brand.id, label: brand.name })),
];

type AssignmentProps = {
  brands: BrandChoice[];
  brandId: string | null;
  endpoint: string;
  reload: () => Promise<void>;
};

function BrandAssignment({
  brands,
  brandId,
  endpoint,
  reload,
}: AssignmentProps) {
  const [pendingValue, setPendingValue] = useState<string>();
  const mutation = useMutation(reload);
  return (
    <div className={s.form}>
      <Select
        label="Marca da loja"
        options={brandOptions(brands)}
        value={pendingValue ?? brandId ?? noBrand}
        onValueChange={async (value) => {
          setPendingValue(value);
          await mutation.execute(endpoint, { brand_id: value === noBrand ? null : value }, "PUT");
          setPendingValue(undefined);
        }}
        disabled={mutation.pending}
      />
      <SaveState {...mutation} />
    </div>
  );
}

function StorefrontCopyForm({
  copy,
  endpoint,
  reload,
}: {
  copy?: StorefrontCopy;
  endpoint: string;
  reload: () => Promise<void>;
}) {
  const mutation = useMutation(reload);
  return (
    <Section title="Textos da vitrine">
      <form
        key={JSON.stringify(copy)}
        className={s.form}
        onSubmit={(event) => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          void mutation.execute(
            endpoint,
            {
              announcement: String(form.get("announcement") ?? "").trim(),
              catalog_intro: String(form.get("catalog_intro") ?? "").trim(),
            },
            "PUT",
          );
        }}
      >
        <div className={s.formFields}>
          <Input
            label="Mensagem da loja na faixa superior"
            name="announcement"
            defaultValue={copy?.announcement}
            maxLength={storefrontCopyLimit}
          />
          <Input
            label="Frase acima do título"
            name="catalog_intro"
            defaultValue={copy?.catalog_intro}
            maxLength={storefrontCopyLimit}
          />
        </div>
        <SaveState {...mutation} />
        <div className={s.actionsEnd}>
          <Button type="submit" loading={mutation.pending}>
            Salvar textos
          </Button>
        </div>
      </form>
    </Section>
  );
}

function jsonObject(text: string): Record<string, unknown> {
  const data: unknown = JSON.parse(text);
  if (!data || typeof data !== "object" || Array.isArray(data)) throw new Error();
  return data as Record<string, unknown>;
}

function StoreCatalogConfiguration({ endpoint }: { endpoint: string }) {
  const resource = useResource<{ overrides: Record<string, unknown>; version: number }>(endpoint);
  const mutation = useMutation(resource.reload);
  const [error, setError] = useState("");

  return (
    <Section title="Configuração do catálogo">
      <details>
        <summary>Regras avançadas da loja</summary>
        <LoadState error={resource.error} loading={!resource.data && resource.loading} retry={resource.reload}>
          {resource.data && (
            <form className={s.form} onSubmit={async (event) => {
              event.preventDefault();
              try {
                const rules = jsonObject(String(new FormData(event.currentTarget).get("rules")));
                setError("");
                await mutation.execute(endpoint, { rules, version: resource.data!.version }, "PUT");
              } catch {
                setError("Informe um objeto JSON válido.");
              }
            }}>
              <Textarea key={resource.data.version} name="rules" label="Configuração da loja (JSON)"
                rows={8} error={error} description="As seções omitidas herdam a configuração da marca."
                defaultValue={JSON.stringify(resource.data.overrides, null, 2)} />
              <SaveState {...mutation} />
              <div className={s.actionsEnd}>
                <Button type="submit" loading={mutation.pending}>Salvar regras da loja</Button>
              </div>
            </form>
          )}
        </LoadState>
      </details>
    </Section>
  );
}

export function StorefrontSettingsSection({ store }: { store: Store }) {
  const endpoint = `/stores/${encodeURIComponent(store.id)}/storefront`;
  const r = useResource<StorefrontSettings>(endpoint);
  return (
    <>
      <Section title="Marca da vitrine">
        <LoadState
          error={r.error}
          loading={r.loading && !r.data}
          retry={r.reload}
        >
          {r.data && (
            <>
              <dl className={s.keyValues}>
                <div>
                  <dt>Pasta de imagens da marca</dt>
                  <dd>{r.data.asset_prefix}</dd>
                </div>
                {!can(store, "store:write") && (
                  <div>
                    <dt>Marca da loja</dt>
                    <dd>
                      {
                        brandOptions(r.data.brands).find(
                          ({ value }) =>
                            value === (r.data?.brand_id ?? noBrand),
                        )?.label
                      }
                    </dd>
                  </div>
                )}
              </dl>
              {can(store, "store:write") && (
                <BrandAssignment
                  brands={r.data.brands}
                  brandId={r.data.brand_id}
                  endpoint={endpoint}
                  reload={r.reload}
                />
              )}
            </>
          )}
        </LoadState>
      </Section>
      {r.data && can(store, "store:write") && (
        <StorefrontCopyForm
          copy={r.data.copy}
          endpoint={endpoint + "/copy"}
          reload={r.reload}
        />
      )}
      {r.data && (
        <CatalogPresentationSettings
          key={r.data.brand_id ?? "generic"}
          store={store}
          endpoint={endpoint + "/presentation"}
        />
      )}
      {r.data && can(store, "store:write") && (
        <StoreCatalogConfiguration endpoint={`/stores/${encodeURIComponent(store.id)}/catalog-configuration`} />
      )}
    </>
  );
}

type AdminStorefront = {
  brands: StorefrontBrand[];
  stores: {
    id: string;
    name: string;
    slug: string;
    tenant_name: string;
    brand_id: string | null;
  }[];
};

const newBrand = "_new";
const fontOptions = Object.entries(storefrontFonts).map(([value, font]) => ({
  value,
  label: font.label,
}));
const colorFields = [
  ["background", "Cor de fundo"],
  ["surface", "Cor das superfícies"],
  ["foreground", "Cor do texto"],
  ["accent", "Cor de destaque"],
] as const;
const brandCopyFields = [
  ["announcement", "Mensagem da marca na faixa superior"],
  ["catalog_heading", "Título do catálogo"],
  ["catalog_emphasis", "Trecho em destaque no fim do título"],
] as const;
const fontSizeFields = [
  ["body_font_size", "Tamanho do texto (px)"],
  ["heading_font_size", "Tamanho do título do catálogo (px)"],
] as const;

function BrandForm({
  brand,
  reload,
  onSaved,
}: {
  brand?: StorefrontBrand;
  reload: () => Promise<void>;
  onSaved: (id: string) => void;
}) {
  const mutation = useMutation(reload);
  const theme = brand?.theme ?? defaultTheme;
  const normalization = brand?.catalog_normalization;
  const [replacements, setReplacements] = useState(() =>
    (normalization?.replacements ?? []).map((rule, id) => ({ ...rule, id })),
  );
  const [configurationError, setConfigurationError] = useState("");
  const [nextReplacement, setNextReplacement] = useState(replacements.length);
  function updateReplacement(id: number, key: "source" | "label", value: string) {
    setReplacements((current) => current.map((rule) => rule.id === id ? { ...rule, [key]: value } : rule));
  }


  return (
    <form
      className={s.form}
      onSubmit={async (event) => {
        event.preventDefault();
        const form = new FormData(event.currentTarget);
        const field = (key: string) => String(form.get(key) ?? "").trim();
        const id = brand?.id ?? field("id");
        const nextTheme: StorefrontTheme = {
          logo_url: field("logo_url") || null,
          banner_url: field("banner_url") || null,
          background: field("background"),
          surface: field("surface"),
          foreground: field("foreground"),
          accent: field("accent"),
          body_font: field("body_font") as StorefrontTheme["body_font"],
          heading_font: field(
            "heading_font",
          ) as StorefrontTheme["heading_font"],
          body_font_size: Number(field("body_font_size")),
          heading_font_size: Number(field("heading_font_size")),
          announcement: field("announcement"),
          catalog_heading: field("catalog_heading"),
          catalog_emphasis: field("catalog_emphasis"),
          header_alignment: field(
            "header_alignment",
          ) as StorefrontTheme["header_alignment"],
          catalog_style: field(
            "catalog_style",
          ) as StorefrontTheme["catalog_style"],
          product_columns: Number(
            field("product_columns"),
          ) as StorefrontTheme["product_columns"],
        };
        let catalogBehavior: Record<string, unknown>;
        let fieldRules: Record<string, unknown>;
        try {
          catalogBehavior = jsonObject(field("catalog_behavior"));
          fieldRules = jsonObject(field("field_rules"));
          setConfigurationError("");
        } catch {
          setConfigurationError("Informe objetos JSON válidos na normalização dos campos e nas regras avançadas.");
          return;
        }
        const catalogNormalization: CatalogNormalization = {
          field_rules: fieldRules as CatalogNormalization["field_rules"],
          replacements: replacements.map(({ source, label }) => ({ source: source.trim(), label: label.trim() })),
          category_source: field("category_source") || "CATEGORIA",

        };
        if (
          await mutation.execute(
            `/admin/storefront/brands/${encodeURIComponent(id)}`,
            {
              name: field("name"),
              asset_prefix: field("asset_prefix"),
              theme: nextTheme,
              catalog_normalization: catalogNormalization,
              catalog_behavior: catalogBehavior,
              version: brand?.version ?? 0,
            },
            "PUT",
          )
        )
          onSaved(id);
      }}
    >
      <div className={s.formFields}>
        <Input
          label="Nome da marca"
          name="name"
          defaultValue={brand?.name}
          maxLength={100}
          required
        />
        <Input
          label="Identificador da marca"
          name="id"
          defaultValue={brand?.id}
          pattern="[a-z0-9]+(?:-[a-z0-9]+)*"
          placeholder="exemplo"
          maxLength={60}
          readOnly={Boolean(brand)}
          required
        />
        <Input
          label="Pasta de imagens"
          name="asset_prefix"
          defaultValue={brand?.asset_prefix}
          pattern="[a-z0-9]+(?:(?:-|/)[a-z0-9]+)*"
          placeholder="exemplo/catalogo"
          maxLength={120}
          required
        />
        <Input
          label="URL do logotipo"
          name="logo_url"
          placeholder="https://"
          defaultValue={theme.logo_url ?? ""}
          maxLength={2048}
        />
        <Input
          label="URL do banner"
          name="banner_url"
          placeholder="https://"
          defaultValue={theme.banner_url ?? ""}
          maxLength={2048}
        />
      </div>
      <div className={s.formFields}>
        {brandCopyFields.map(([name, label]) => (
          <Input
            key={name}
            label={label}
            name={name}
            defaultValue={theme[name]}
            maxLength={storefrontCopyLimit}
          />
        ))}
      </div>
      <div className={s.formFields}>
        {colorFields.map(([name, label]) => (
          <Input
            key={name}
            type="color"
            label={label}
            name={name}
            defaultValue={theme[name]}
          />
        ))}
      </div>
      <div className={s.formFields}>
        <Select
          name="body_font"
          label="Fonte do texto"
          options={fontOptions}
          defaultValue={theme.body_font}
        />
        <Select
          name="heading_font"
          label="Fonte dos títulos"
          options={fontOptions}
          defaultValue={theme.heading_font}
        />
        {fontSizeFields.map(([name, label]) => (
          <Input
            key={name}
            label={label}
            name={name}
            type="number"
            min={storefrontFontSizes[name].min}
            max={storefrontFontSizes[name].max}
            defaultValue={theme[name] ?? storefrontFontSizes[name].default}
            required
          />
        ))}
        <Select
          name="header_alignment"
          label="Alinhamento do cabeçalho"
          defaultValue={theme.header_alignment}
          options={[
            { value: "left", label: "À esquerda" },
            { value: "center", label: "Centralizado" },
          ]}
        />
        <Select
          name="catalog_style"
          label="Estilo do catálogo"
          defaultValue={theme.catalog_style ?? defaultTheme.catalog_style}
          options={[
            { value: "standard", label: "Padrão" },
            { value: "editorial", label: "Editorial" },
          ]}
        />
        <Select
          name="product_columns"
          label="Colunas em telas largas"
          defaultValue={String(theme.product_columns)}
          options={[2, 3, 4].map((n) => ({
            value: String(n),
            label: String(n),
          }))}
        />
      </div>
      <details open={configurationError ? true : undefined}>
        <summary>Normalização dos campos do catálogo</summary>
        <Input label="Classificação de origem da categoria da vitrine" name="category_source"
          description="O nível do ERP que alimenta a categoria, por exemplo CATEGORIA ou GRUPO."
          defaultValue={normalization?.category_source ?? "CATEGORIA"} maxLength={100} />
        <Textarea name="field_rules" label="Regras por campo (JSON)" rows={10}
          description="Use a chave exata do campo. A categoria também usa as regras da classificação escolhida."
          defaultValue={JSON.stringify(normalization?.field_rules ?? {}, null, 2)} />
        <details>
          <summary>Como configurar os campos</summary>
          <p>Use <code>classification:GRUPO</code> para uma classificação ou <code>variant:TAMANHO</code> para um atributo de variante. O primeiro <code>equals</code> ou <code>contains</code> correspondente define o rótulo.</p>
          <p>Um <code>fallback</code> substitui valores sem regra. Use <code>format</code> para padronizar esses valores sem agrupá-los.</p>
          <pre>{JSON.stringify({
            "variant:TAMANHO": {
              rules: [{ equals: ["RN"], label: "Recém-nascido" }],
              format: "age_in_months",
            },
            "classification:GÊNERO": { format: "lowercase" },
          }, null, 2)}</pre>
        </details>
      </details>
      <details>
        <summary>Vocabulário da vitrine</summary>
        {replacements.map(({ id, source, label }) => (
          <div key={id} className={s.formFields}>
            <Input label="Termo de origem" value={source} maxLength={100}
              required onChange={(event) => updateReplacement(id, "source", event.target.value)} />
            <Input label="Termo na vitrine" value={label} maxLength={100}
              required onChange={(event) => updateReplacement(id, "label", event.target.value)} />
            <Button type="button" variant="ghost" onClick={() =>
              setReplacements((current) => current.filter((rule) => rule.id !== id))
            }>Remover</Button>
          </div>
        ))}
        <Button type="button" variant="secondary" disabled={replacements.length >= 50} onClick={() => {
          setReplacements((current) => [...current, { id: nextReplacement, source: "", label: "" }]);
          setNextReplacement((id) => id + 1);
        }}>Adicionar substituição</Button>
      </details>
      <details open={configurationError ? true : undefined}>
        <summary>Regras avançadas da marca</summary>
        <Textarea name="catalog_behavior" label="Configuração do catálogo (JSON)" rows={12}
          defaultValue={JSON.stringify(brand?.catalog_behavior ?? {}, null, 2)} />
        <details>
          <summary>O que estas regras configuram</summary>
          <dl>
            <div><dt>Filtros e apresentação</dt><dd><code>presentation</code> define os padrões. <code>derived_facets</code> cria filtros a partir do nome e dos campos do catálogo. <code>field_labels</code> muda os nomes dos filtros e <code>variant_defaults</code> fornece valores para variantes sem atributo.</dd></div>
            <div><dt>Estoque e mídia</dt><dd><code>stock</code> determina quais produtos entram na vitrine. <code>media</code> define as origens de imagens, a identificação de variantes pelo SKU e os marcadores de fotos de modelo, conjunto e detalhe.</dd></div>
            <div><dt>Dados públicos e operação</dt><dd><code>projection</code> escolhe campos opcionais da API. <code>seasonal</code> configura a coleção e a grade de compras. <code>customer_traits</code>, <code>recommendation_fields</code> e <code>customer_preferences</code> configuram o histórico, as recomendações e as preferências no CRM.</dd></div>
          </dl>
        </details>
      </details>
      <SaveState error={configurationError || mutation.error} saved={false} />
      <div className={s.actionsEnd}>
        <Button type="submit" loading={mutation.pending}>
          {brand ? "Salvar marca" : "Criar marca"}
        </Button>
      </div>
    </form>
  );
}

export function AdminStorefrontSettings() {
  const r = useResource<AdminStorefront>("/admin/storefront");
  const [brandId, setBrandId] = useState(newBrand);
  const [brandSaved, setBrandSaved] = useState(false);
  const [storeId, setStoreId] = useState("");
  const brand = r.data?.brands.find(({ id }) => id === brandId);
  const store = r.data?.stores.find(({ id }) => id === storeId);
  return (
    <LoadState error={r.error} loading={r.loading && !r.data} retry={r.reload}>
      {r.data && (
        <>
          <Section
            title="Marcas das vitrines"
            description="As alterações se aplicam às lojas da marca. Informe URLs HTTPS ou caminhos de marca internos e cores com contraste de leitura."
          >
            <Select
              label="Configuração da marca"
              options={[
                { value: newBrand, label: "Nova marca" },
                ...r.data.brands.map(({ id, name }) => ({
                  value: id,
                  label: name,
                })),
              ]}
              value={brandId}
              onValueChange={(id) => {
                setBrandSaved(false);
                setBrandId(id);
              }}
            />
            <SaveState error="" saved={brandSaved} />
            <BrandForm
              key={brand ? `${brand.id}:${brand.version}` : brandId}
              brand={brand}
              onSaved={(id) => {
                setBrandSaved(true);
                setBrandId(id);
              }}
              reload={r.reload}
            />
          </Section>
          <Section title="Vitrines por loja">
            {r.data.stores.length ? (
              <>
                <Select
                  label="Loja"
                  value={storeId}
                  placeholder="Selecione a loja"
                  onValueChange={setStoreId}
                  options={r.data.stores.map(
                    ({ id, name, tenant_name, slug }) => ({
                      value: id,
                      label: `${tenant_name} · ${name} (/${slug})`,
                    }),
                  )}
                />
                {store && (
                  <>
                    <ExternalAction href={storefrontPath(store.slug)}>
                      Ver loja pública
                    </ExternalAction>
                    <BrandAssignment
                      key={store.id}
                      brands={r.data.brands}
                      brandId={store.brand_id}
                      endpoint={`/admin/stores/${encodeURIComponent(store.id)}/storefront`}
                      reload={r.reload}
                    />
                  </>
                )}
              </>
            ) : (
              <p>Nenhuma loja com vitrine habilitada.</p>
            )}
          </Section>
        </>
      )}
    </LoadState>
  );
}
