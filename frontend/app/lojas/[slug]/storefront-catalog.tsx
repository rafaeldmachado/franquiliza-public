"use client";

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
  type RefObject,
} from "react";
import { Heart, ImageOff, MessageCircle, Minus, Plus, ShoppingBag, Smartphone, Trash2 } from "lucide-react";
import { Alert } from "@/components/arc/alert/alert";
import { Badge } from "@/components/arc/badge/badge";
import { Button } from "@/components/arc/button/button";
import {
  Drawer,
  DrawerContent,
  DrawerTrigger,
} from "@/components/arc/drawer/drawer";
import { SearchField } from "@/components/arc/search-field/search-field";
import SegmentedControl from "@/components/arc/segmented-control/segmented-control";
import { MultiSelect } from "@/components/arc/select/multi-select";
import { Select } from "@/components/arc/select/select";
import {
  ProductTile,
  NothingHere,
  ExternalAction,
} from "@/components/workspace/ui";
import { money } from "@/lib/api";
import { isPublicProductImage, type CatalogProduct, type FacetOption, type FilterGroup, type PublicStore } from "@/lib/storefront";
import { originalPrice, priceKey, summarizePrices } from "@/lib/storefront-pricing";
import { StorefrontCustomerDialog, useStorefrontCustomer } from "./storefront-customer";
import { migrateFilterValues, photoKey, rememberFilterValues, restoreFilterValues } from "./storefront-preferences";
import { StorefrontGallery } from "./storefront-gallery";
import type { CartSource, StorefrontActivity } from "./storefront-activity";
import { StorefrontPrivacy, useStorefrontPrivacy } from "./storefront-privacy";
import { storefrontApi, useStorefrontPages } from "./use-storefront-pages";
import s from "./storefront.module.css";

const normalize = (value: string) =>
  value.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLocaleLowerCase("pt-BR");
const compare = (a: string, b: string) =>
  a.localeCompare(b, "pt-BR", { numeric: true });

const all = "_all";
const managedImage = /^\/api\/v1\/public\/(?:stores|brands)\/.*\/([a-f0-9]{64})\.webp$/;

function groupChoices<T extends { label: string }>(choices: T[], configured: FilterGroup[]) {
  if (!configured.length) return [{ options: choices }];
  const unmatched = new Map<string, T[]>();
  for (const choice of choices) {
    const key = choice.label.toLocaleLowerCase("pt-BR");
    unmatched.set(key, [...(unmatched.get(key) ?? []), choice]);
  }
  const groups = configured.flatMap(({ label, values }) => {
    const options = values.flatMap((value) => {
      const key = value.toLocaleLowerCase("pt-BR");
      const options = unmatched.get(key) ?? [];
      unmatched.delete(key);
      return options;
    });
    return options.length ? [{ label, options }] : [];
  });
  if (unmatched.size) groups.push({ label: "Outros", options: [...unmatched.values()].flat() });
  return groups;
}

function groupByField(choices: FacetOption[], configured: FilterGroup[]) {
  const groups = new Map(configured.map(({ label }) => [label, [] as FacetOption[]]));
  for (const choice of choices) {
    const label = choice.group ?? "Outros";
    if (!groups.has(label)) groups.set(label, []);
    groups.get(label)!.push(choice);
  }
  return Array.from(groups, ([label, options]) => ({ label, options })).filter(({ options }) => options.length > 0);
}

type Bag = Record<string, number>;
type CatalogGroup = { id: string; items: CatalogProduct[]; images: string[]; visible: boolean };

const sortOptions = [
  { value: "default", label: "Ordem do catálogo" },
  { value: "best-sellers", label: "Mais vendidos" },
  { value: "newest", label: "Novidades" },
  { value: "discount", label: "Maior desconto" },
  { value: "price-asc", label: "Menor preço" },
  { value: "price-desc", label: "Maior preço" },
];

function groupProducts(products: CatalogProduct[]) {
  const groups = new Map<string, CatalogProduct[]>();
  for (const item of products) {
    const id = item.group_id ? "group:" + item.group_id : "sku:" + item.id;
    const group = groups.get(id);
    if (group) group.push(item);
    else groups.set(id, [item]);
  }
  return [...groups];
}

function galleryImages(items: CatalogProduct[], unavailable?: ReadonlySet<string>) {
  const images = new Map<string, { url: string; priority: number }>();
  for (const item of items) {
    for (const url of [item.image, ...(item.images ?? [])]) {
      if (!isPublicProductImage(url) || unavailable?.has(url)) continue;
      // Several SKUs may share the same upload under different product URLs.
      const key = managedImage.exec(url)?.[1] ?? url;
      const priority = item.photo_priority?.[url] ?? 2;
      if (priority < (images.get(key)?.priority ?? Infinity)) images.set(key, { url, priority });
    }
  }
  return [...images.values()].sort((a, b) => a.priority - b.priority).map(({ url }) => url);
}

function description(item: CatalogProduct, field?: string | null) {
  const option = field ? item.facets?.[field]?.join(" / ") : undefined;
  return [
    item.name,
    item.reference && `ref. ${item.reference}`,
    item.variant_summary,
    option,
  ]
    .filter(Boolean)
    .join(" · ");
}

type BagEntry = { item: CatalogProduct; quantity: number };

function discountPercent(item: CatalogProduct) {
  const original = originalPrice(item);
  return original && item.price !== null
    ? Math.floor(((original - item.price) / original) * 100 + 1e-9)
    : 0;
}

function Price({
  price,
  original,
  from = false,
}: {
  price: number | null;
  original?: number | null;
  from?: boolean;
}) {
  if (price === null) return <span>Sob consulta</span>;
  return (
    <>
      {from && <span className={s.priceQualifier}>A partir de</span>}
      {original != null && <del>{money(original)}</del>}
      <strong>{money(price)}</strong>
    </>
  );
}

function CatalogCard({
  items,
  images,
  onPhotoUnavailable,
  onCoverLoaded,
  coverLoaded,
  visible = true,
  onDetailChange,
  field,
  label,
  bag,
  onChange,
  whatsapp,
  showPrices,
  focusedOption,
  editorial,
  style,
  group,
  position,
  activity,
  favorite,
  shared,
}: {
  items: CatalogProduct[];
  images: string[];
  onPhotoUnavailable: (url: string) => void;
  onCoverLoaded?: (group: string, url: string) => void;
  coverLoaded?: boolean;
  visible?: boolean;
  onDetailChange?: (open: boolean) => void;
  field: string | null;
  label?: string;
  bag: Bag;
  onChange: (item: CatalogProduct, delta: number, source: CartSource) => void;
  whatsapp?: (text: string) => string;
  showPrices: boolean;
  focusedOption: boolean;
  editorial: boolean;
  style: CSSProperties;
  group: string;
  position: number;
  activity?: StorefrontActivity;
  favorite: { liked: boolean; busy: boolean; toggle: () => void };
  shared?: { photo?: string; onClose: () => void };
}) {
  const [legacyOption, setLegacyOption] = useState("");
  const first = items[0];
  const image = images[0];
  const reportCoverLoaded = useCallback((url: string) => onCoverLoaded?.(group, url), [group, onCoverLoaded]);
  const quick = new Map<
    string,
    { option: string; variants: CatalogProduct[] }
  >();
  if (field) {
    for (const item of items) {
      const option = item.facets?.[field]?.join(" / ");
      if (!option || (item.stock ?? 0) < 1) continue;
      const key = JSON.stringify([
        normalize(option),
        showPrices ? priceKey(item) : null,
      ]);
      const choice = quick.get(key);
      if (choice) choice.variants.push(item);
      else quick.set(key, { option, variants: [item] });
    }
  }
  const choices = Array.from(quick.values(), ({ variants }) => variants[0]);
  const { price, original, from, sharedKey } = summarizePrices(
    choices.length ? choices : items,
  );
  const direct = Boolean(
    field && first.sku_add && (first.stock ?? 0) >= 1 && !quick.size,
  );
  const legacy =
    !quick.size && !direct ? [...new Set(first.variants?.filter(Boolean))] : [];
  const enlarged = focusedOption && quick.size === 1;
  const discount = editorial && showPrices ? discountPercent(first) : 0;
  const videos = [...new Set(items.flatMap((item) => item.videos ?? []))]
    .filter((url) => url.startsWith("https://"));
  const commonDiscount =
    discount > 0 && items.every((item) => discountPercent(item) === discount);

  const category = first.category?.replace(/^\s*\d+\s*[-–—.:]\s*/, "").trim();
  const productDescription = first.description?.trim();
  const bagCount = items.reduce((count, item) => count + (bag[item.id] ?? 0), 0);
  const addOptions = (source: CartSource) => (
    <>
      {direct && (
        <Button
          className={s.directAdd}
          size="sm"
          variant="secondary"
          aria-label={`Adicionar ${description(first)}`}
          disabled={(bag[first.id] ?? 0) >= Math.floor(first.stock ?? 0)}
          onClick={() => onChange(first, 1, source)}
        >
          <Plus size={16} aria-hidden="true" /> Adicionar
          {(bag[first.id] ?? 0) > 0 && (
            <span className={s.optionCount} aria-hidden="true">
              {bag[first.id]}
            </span>
          )}
        </Button>
      )}
      {field && quick.size > 0 && (
        <div
          className={s.variantOptions}
          role="group"
          aria-label={`${label} de ${first.name}`}
        >
          {[...quick.entries()]
            .sort(([, a], [, b]) => compare(a.option, b.option))
            .map(([key, { option, variants }]) => {
              const candidate = variants.find(
                (item) => (bag[item.id] ?? 0) < Math.floor(item.stock ?? 0),
              );
              const item = candidate ?? variants[0];
              const count = variants.reduce(
                (sum, variant) => sum + (bag[variant.id] ?? 0),
                0,
              );
              const showOptionPrice = showPrices && priceKey(item) !== sharedKey;
              const amountLabel = showOptionPrice
                ? `, ${item.price === null ? "sob consulta" : money(item.price)}`
                : "";
              return (
                <Button
                  key={key}
                  size="sm"
                  variant="secondary"
                  className={enlarged ? s.directAdd : s.variantButton}
                  aria-label={`Adicionar ${description(item, field)}${amountLabel}`}
                  disabled={!candidate}
                  onClick={() => onChange(item, 1, source)}
                >
                  <span className={s.variantLabel}>
                    <span>{enlarged ? `Adicionar · ${option}` : option}</span>
                    {showOptionPrice && (
                      <small>
                        <Price
                          price={item.price}
                          original={originalPrice(item)}
                        />
                      </small>
                    )}
                  </span>
                  {count > 0 && (
                    <span className={s.optionCount} aria-hidden="true">
                      {count}
                    </span>
                  )}
                </Button>
              );
            })}
        </div>
      )}
    </>
  );

  const gallery = (
    <StorefrontGallery
      name={first.name}
      images={images}
      onPhotoUnavailable={onPhotoUnavailable}
      onCoverLoaded={shared ? undefined : reportCoverLoaded}
      coverLoaded={coverLoaded}
      videos={videos}
      editorial={editorial}
      style={style}
      shared={shared}
      shareSku={(url) => items.find((item) =>
        item.image === url || item.images?.includes(url ?? "") || item.videos?.includes(url ?? "")
      )?.id ?? first.id}
      onDetailChange={(open) => {
        onDetailChange?.(open);
        activity?.showDetail(open, first.analytics_ref, position);
      }}
      actions={
        <Button variant="secondary" aria-pressed={favorite.liked} disabled={favorite.busy} onClick={favorite.toggle}>
          <Heart size={16} fill={favorite.liked ? "currentColor" : "none"} aria-hidden="true" />
          {favorite.liked ? "Curtida" : "Curtir"}
        </Button>
      }
      details={
        <>
          {first.reference && <p>Ref. {first.reference}</p>}
          {category && <p>{category}</p>}
          {first.variant_summary && <p>{first.variant_summary}</p>}
          {productDescription && productDescription !== first.name && (
            <p>{productDescription}</p>
          )}
          {showPrices && (
            <p className={s.referencePrice}>
              <Price price={price} original={original} from={from} />
            </p>
          )}
          {quick.size > 0 && <p className={s.photoOptionLabel}>{label}</p>}
          {addOptions("detail")}
          {legacy.length > 0 && <p>Opções: {legacy.join(" · ")}</p>}
          <span className={s.srOnly} role="status">
            {bagCount > 0 && `${bagCount} na sacola`}
          </span>
        </>
      }
    />
  );
  if (shared) return gallery;

  return (
    <ProductTile
      className={visible ? s.catalogTile : `${s.catalogTile} ${s.catalogTilePending}`}
      product={{ ...first, image }}
      analyticsCard={visible && activity && first.analytics_ref ? { group, proof: first.analytics_ref } : undefined}
      titlePrefix={editorial && first.reference ? (
        <p className={s.reference}>Ref. {first.reference}</p>
      ) : undefined}
      media={gallery}
      mediaFallback={
        <div className={s.missingImage} aria-hidden="true">
          <ImageOff size={24} strokeWidth={1.25} />
        </div>
      }
      mediaAccessory={
        <>
          {commonDiscount && (
            <Badge className={s.discount} size="sm">
              <span className={s.srOnly}>{discount}% de desconto</span>
              <span aria-hidden="true">−{discount}%</span>
            </Badge>
          )}
          <Button
            className={s.cardHeart}
            variant="secondary"
            size="sm"
            aria-label={`Curtir ${first.name}`}
            aria-pressed={favorite.liked}
            disabled={favorite.busy}
            onClick={favorite.toggle}
          >
            <Heart size={16} fill={favorite.liked ? "currentColor" : "none"} aria-hidden="true" />
          </Button>
        </>
      }
      summary={
        <div className={s.cardSummary}>
          {((!editorial && first.reference) || first.variant_summary) && (
            <p className={s.cardMeta}>
              {!editorial && first.reference && (
                <span>Ref. {first.reference}</span>
              )}
              {first.variant_summary && <span>{first.variant_summary}</span>}
            </p>
          )}
          {showPrices && (
            <p className={s.referencePrice}>
              <Price price={price} original={original} from={from} />
            </p>
          )}
        </div>
      }
    >
      {addOptions("catalog")}
      {legacy.length > 0 && (
        <Select
          label={`Opção de ${first.name}`}
          labelHidden
          contentClassName={s.storeMenu}
          contentStyle={style}
          placeholder="Escolha a opção"
          value={legacyOption}
          options={legacy.map((value) => ({ value, label: value }))}
          onValueChange={setLegacyOption}
        />
      )}
      {whatsapp && !quick.size && !direct && (
        <ExternalAction
          href={whatsapp(
            `Olá! Tenho interesse em ${description(first)}${legacyOption ? ", opção " + legacyOption : ""}.`,
          )}
          onActivate={() => activity?.product("whatsapp_product", first.analytics_ref, position)}
        >
          Consultar produto
        </ExternalAction>
      )}
    </ProductTile>
  );
}

function BagWhatsApp({ href, onActivate }: { href: string; onActivate: () => void }) {
  return (
    <a className={s.whatsappAction} href={href} target="_blank" rel="noopener noreferrer"
      onClick={onActivate} onAuxClick={(event) => { if (event.button === 1) onActivate(); }}>
      <MessageCircle size={16} aria-hidden="true" />
      Enviar pelo WhatsApp
    </a>
  );
}

function BagContents({
  entries,
  field,
  onChange,
  total,
  href,
  showPrices,
  style,
  quickTrigger,
  editorial,
  activity,
}: {
  entries: BagEntry[];
  field: string;
  onChange: (item: CatalogProduct, delta: number, source: CartSource) => void;
  total: number | null;
  href?: string;
  showPrices: boolean;
  style: CSSProperties;
  quickTrigger: RefObject<HTMLButtonElement | null>;
  editorial: boolean;
  activity?: StorefrontActivity;
}) {
  return (
    <DrawerContent
      side="right"
      title="Sacola"
      description="Revise os itens antes de consultar a loja."
      className={s.bagSurface}
      bodyClassName={s.bagDrawerBody}
      data-catalog-style={editorial ? "editorial" : "standard"}
      style={style}
      onCloseAutoFocus={(event) => {
        const trigger = quickTrigger.current;
        quickTrigger.current = null;
        if (trigger?.isConnected) {
          event.preventDefault();
          trigger.focus();
        }
      }}
    >
      {entries.length ? (
        <>
          <ul className={s.bagItems}>
            {entries.map(({ item, quantity }) => (
              <li key={item.id}>
                <div className={s.bagPhoto}>
                  {item.image ? (
                    <img src={item.image} alt="" referrerPolicy="no-referrer" />
                  ) : (
                    <ImageOff size={18} strokeWidth={1.5} aria-hidden="true" />
                  )}
                </div>
                <div className={s.bagItem}>
                  <strong>{item.name}</strong>
                  <p>
                    {[
                      item.reference,
                      item.variant_summary,
                      ...(item.facets?.[field] ?? []),
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </p>
                  {showPrices && (
                    <div className={s.linePrice}>
                      <Price
                        price={item.price}
                        original={originalPrice(item)}
                      />
                    </div>
                  )}
                  <div className={s.quantities}>
                    <Button
                      variant="secondary"
                      size="sm"
                      aria-label={`Diminuir ${description(item, field)}`}
                      onClick={() => onChange(item, -1, "drawer")}
                    >
                      {quantity === 1 ? (
                        <Trash2 size={14} aria-hidden="true" />
                      ) : (
                        <Minus size={14} aria-hidden="true" />
                      )}
                    </Button>
                    <span>{quantity}</span>
                    <Button
                      variant="secondary"
                      size="sm"
                      aria-label={`Aumentar ${description(item, field)}`}
                      disabled={quantity >= Math.floor(item.stock ?? 0)}
                      onClick={() => onChange(item, 1, "drawer")}
                    >
                      <Plus size={14} aria-hidden="true" />
                    </Button>
                  </div>
                </div>
              </li>
            ))}
          </ul>
          <div className={s.bagFooter}>
            {showPrices && (
              <div className={s.bagTotal}>
                <span>Total estimado</span>
                <strong>
                  {total === null ? "Sob consulta" : money(total)}
                </strong>
              </div>
            )}
            {href && (
              <>
                <p>A loja confirma a disponibilidade e os valores pelo WhatsApp.</p>
                <BagWhatsApp href={href} onActivate={() => activity?.whatsapp("drawer", entries.length)} />
              </>
            )}
          </div>
        </>
      ) : (
        <NothingHere
          title="Sacola vazia"
          icon={<ShoppingBag aria-hidden="true" />}
        />
      )}
    </DrawerContent>
  );
}

export function StorefrontCatalog({
  shop,
  whatsapp,
  style,
  header,
  banner,
}: {
  shop: PublicStore;
  header: (bag: ReactNode) => ReactNode;
  banner?: ReactNode;
  whatsapp?: (text: string) => string;
  style: CSSProperties;
}) {
  const {
    primary_filter: primary,
    secondary_filters: secondary,
    quick_add: quickField,
    multi_select: multiFields = [],
    multi_select_labels: multiLabels = {},
    filter_groups: filterGroups = {},
    filter_group_fields: filterGroupFields = {},
    remembered_filter: rememberedField,
    retention_months: retentionMonths,
    legacy_storage_namespace: legacyNamespace,
  } = shop.presentation;
  const [search, setSearch] = useState("");
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [sort, setSort] = useState("");
  const [multiFilters, setMultiFilters] = useState<Record<string, string[]>>({});
  const [likedOnly, setLikedOnly] = useState(false);
  const [likeRevision, setLikeRevision] = useState(0);
  const [shared, setShared] = useState<{ items: CatalogProduct[]; photo?: string }>();
  const [checkingShare, setCheckingShare] = useState(true);
  const customer = useStorefrontCustomer(shop.slug, checkingShare || Boolean(shared));
  const hasCustomer = Boolean(customer.customer);
  const customerLabel = customer.customer?.name || customer.customer?.phone || "Cadastrar";
  useEffect(() => { if (!hasCustomer) setLikedOnly(false); }, [hasCustomer]);
  const preferenceKey = rememberedField
    ? `franquiliza:facets:v1:${shop.slug}:${encodeURIComponent(rememberedField)}`
    : null;
  const rememberedOptions = rememberedField ? shop.facet_options[rememberedField] : undefined;
  useEffect(() => {
    if (!rememberedField || !preferenceKey || !rememberedOptions) return;
    if (legacyNamespace) {
      migrateFilterValues(preferenceKey, `${legacyNamespace}:${shop.slug}`, retentionMonths);
    }
    const selected = restoreFilterValues(preferenceKey, retentionMonths, rememberedOptions);
    setMultiFilters((current) => ({ ...current, [rememberedField]: selected }));
  }, [rememberedField, preferenceKey, rememberedOptions, legacyNamespace, retentionMonths, shop.slug]);
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const product = params.get("produto");
    const photo = params.get("foto");
    const controller = new AbortController();
    async function openSharedProduct() {
      if (!product || product.length > 200) {
        setCheckingShare(false);
        return;
      }
      try {
        const response = await fetch(storefrontApi(shop.slug, new URLSearchParams({ detail: product })), {
          signal: controller.signal, cache: "no-store",
        });
        if (!response.ok) throw new Error();
        const { products: items }: { products: CatalogProduct[] } = await response.json();
        if (!items.length) throw new Error();
        let selected: string | undefined;
        if (photo && /^[a-f0-9]{24}$/.test(photo)) {
          const media = [...galleryImages(items), ...items.flatMap((item) => item.videos ?? [])];
          const keys = await Promise.all(media.map((url) => photoKey(url)));
          selected = media[keys.indexOf(photo)];
        }
        if (!controller.signal.aborted) setShared({ items, photo: selected });
      } catch {
        if (!controller.signal.aborted) setNotice("A peça compartilhada está indisponível.");
      } finally {
        if (!controller.signal.aborted) setCheckingShare(false);
      }
    }
    void openSharedProduct();
    return () => controller.abort();
  }, [shop.slug]);
  const [bag, setBag] = useState<Bag | null>(null);
  const [bagProducts, setBagProducts] = useState<Record<string, CatalogProduct>>({});
  const sentinel = useRef<HTMLDivElement>(null);
  const grid = useRef<HTMLDivElement>(null);
  const observedQuery = useRef<string | undefined>(undefined);
  const [bagOpen, setBagOpen] = useState(false);
  const quickTrigger = useRef<HTMLButtonElement | null>(null);
  const editorial = shop.brand?.theme.catalog_style === "editorial";
  const heading = shop.brand?.theme.catalog_heading;
  const emphasis = shop.brand?.theme.catalog_emphasis;
  const intro = shop.copy?.catalog_intro;
  const showHeading = editorial || Boolean(heading || emphasis || intro);
  const [notice, setNotice] = useState("");
  const showPrices = shop.show_prices !== false;
  const term = search.trim();
  const selections = Object.fromEntries(Object.entries(filters).filter(([, value]) => value));
  const query = new URLSearchParams();
  if (term) query.set("q", term);
  const selectedFacets = {
    ...selections,
    ...Object.fromEntries(multiFields.flatMap((key) =>
      multiFilters[key]?.length ? [[key, multiFilters[key]]] : [],
    )),
  };
  if (Object.keys(selectedFacets).length) query.set("facets", JSON.stringify(selectedFacets));
  if (likedOnly && customer.customer) {
    query.set("liked", "true");
    query.set("liked_revision", String(likeRevision));
  }
  if (sort) query.set("sort", sort);
  const queryKey = query.toString();
  const {
    ready, products, replacing, pending, failedPage, hasMore, more, retry, cancelMore, options: availableOptions,
  } = useStorefrontPages(shop, queryKey, likedOnly ? customer.customer?.token : undefined);
  const privacy = useStorefrontPrivacy(Boolean(shop.analytics), shop.slug, {
    filters: selections, sort, search: Boolean(term),
  });
  const { activity } = privacy;
  const storageKey = `franquiliza:bag:v1:${shop.slug}`;
  useEffect(() => {
    const controller = new AbortController();
    let restored: Bag = {};
    try {
      const saved: unknown = JSON.parse(sessionStorage.getItem(storageKey) ?? "{}");
      if (saved && typeof saved === "object" && !Array.isArray(saved)) {
        restored = Object.fromEntries(
          Object.entries(saved).filter(
            ([id, quantity]) =>
              id.length <= 200 && Number.isSafeInteger(quantity) && quantity > 0,
          ),
        );
      }
    } catch {
      /* The current visit can still use the bag. */
    }
    setBag(restored);
    const initialIds = new Set(shop.products.map(({ id }) => id));
    const ids = Object.keys(restored).filter((id) => id && !initialIds.has(id));
    async function restoreProducts() {
      for (let offset = 0; offset < ids.length; offset += 50) {
        const params = new URLSearchParams();
        for (const id of ids.slice(offset, offset + 50)) params.append("sku", id);
        try {
          const response = await fetch(storefrontApi(shop.slug, params), {
            signal: controller.signal,
            cache: "no-store",
          });
          if (!response.ok || controller.signal.aborted) return;
          const { products: restoredProducts }: { products: CatalogProduct[] } =
            await response.json();
          if (controller.signal.aborted) return;
          setBagProducts((current) => ({
            ...Object.fromEntries(restoredProducts.map((item) => [item.id, item])),
            ...current,
          }));
        } catch {
          return;
        }
      }
    }
    if (ids.length) void restoreProducts();
    return () => controller.abort();
  }, [shop.products, shop.slug, storageKey]);
  useEffect(() => {
    if (bag === null) return;
    try {
      sessionStorage.setItem(storageKey, JSON.stringify(bag));
    } catch {
      /* The current visit can still use the bag. */
    }
  }, [bag, storageKey]);

  const [unavailableImages, setUnavailableImages] = useState<ReadonlySet<string>>(() => new Set());
  const photoUnavailable = useCallback((url: string) => {
    setUnavailableImages((current) => current.has(url) ? current : new Set([...current, url]));
  }, []);
  const [loadedCovers, setLoadedCovers] = useState<{ query: string; covers: ReadonlyMap<string, string> }>();
  const coverLoaded = useCallback((id: string, url: string) => {
    setLoadedCovers((current) => {
      const covers = current?.query === queryKey ? current.covers : new Map<string, string>();
      if (covers.get(id) === url) return current;
      return { query: queryKey, covers: new Map(covers).set(id, url) };
    });
  }, [queryKey]);
  const detailOpen = useRef(false);
  const [pausedCards, setPausedCards] = useState<ReadonlyMap<string, number> | null>(null);
  const { groups, checkingPhotos } = useMemo(() => {
    const photographed: CatalogGroup[] = [];
    const pictureless: CatalogGroup[] = [];
    let checkingPhotos = false;
    const covers = loadedCovers?.query === queryKey ? loadedCovers.covers : undefined;
    for (const [id, items] of groupProducts(products)) {
      const images = galleryImages(items, unavailableImages);
      if (images.length) {
        checkingPhotos ||= covers?.get(id) !== images[0];
        photographed.push({ id, items, images, visible: !checkingPhotos });
      } else {
        pictureless.push({ id, items, images, visible: false });
      }
    }
    // A later page can still contain valid photos after a broken URL.
    if (!hasMore && !checkingPhotos) {
      for (const group of pictureless) group.visible = true;
    }
    const groups = [...photographed, ...pictureless];
    if (pausedCards) {
      for (const group of groups) group.visible = pausedCards.has(group.id);
      groups.sort((a, b) =>
        (pausedCards.get(a.id) ?? groups.length) - (pausedCards.get(b.id) ?? groups.length));
    }
    return { groups, checkingPhotos };
  }, [products, unavailableImages, loadedCovers, queryKey, hasMore, pausedCards]);

  const changeDetail = useCallback((open: boolean) => {
    detailOpen.current = open;
    if (open) {
      setPausedCards((previous) => previous ??
        new Map(groups.filter(({ visible }) => visible).map(({ id }, index) => [id, index])));
      cancelMore();
    } else if (!hasMore) {
      setPausedCards(null);
    }
  }, [cancelMore, groups, hasMore]);

  useEffect(() => { setPausedCards(null); }, [queryKey]);
  useEffect(() => {
    if (!pausedCards) return;
    // Resume the list on the next scroll after focus has returned from details.
    const resume = () => {
      if (!detailOpen.current) setPausedCards(null);
    };
    window.addEventListener("scroll", resume, { passive: true });
    return () => window.removeEventListener("scroll", resume);
  }, [pausedCards]);

  useEffect(() => {
    const target = sentinel.current;
    if (!target || !hasMore || pending || failedPage || checkingPhotos || pausedCards || shared || typeof IntersectionObserver === "undefined") {
      return;
    }
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting && !detailOpen.current) more();
    }, { rootMargin: "480px 0px" });
    observer.observe(target);
    return () => observer.disconnect();
  }, [hasMore, pending, failedPage, more, checkingPhotos, pausedCards, shared]);

  const options = useMemo(() => {
    const result = new Map<string, FacetOption[]>();
    for (const [key, choices] of Object.entries(shop.facet_options)) {
      result.set(key, [...choices].sort(({ label: a }, { label: b }) => compare(a, b)));
    }
    return result;
  }, [shop.facet_options]);
  useEffect(() => {
    if (!activity || !ready) return;
    const applied = new URLSearchParams(queryKey);
    const filters: Record<string, string | string[]> = JSON.parse(applied.get("facets") ?? "{}");
    activity.applied({ filters, sort: applied.get("sort") ?? "", search: applied.has("q") },
      (field, value) => shop.facet_options[field]?.find((item) => item.value === value)?.analytics_ref);
  }, [activity, queryKey, ready, shop.facet_options]);
  useEffect(() => {
    if (!activity) return;
    activity.cards(grid.current, !ready, ready && observedQuery.current !== queryKey);
    if (ready) observedQuery.current = queryKey;
  }, [activity, groups, queryKey, ready]);
  useEffect(() => { activity?.drawer(bagOpen); }, [activity, bagOpen]);
  const visibleById = useMemo(
    () => new Map(products.map((item) => [item.id, item])),
    [products],
  );
  const initialById = useMemo(
    () => new Map(shop.products.map((item) => [item.id, item])),
    [shop.products],
  );
  const entries = Object.entries(bag ?? {}).flatMap(([id, saved]) => {
    const item = visibleById.get(id) ?? bagProducts[id] ?? initialById.get(id);
    const quantity = Math.min(saved, Math.floor(item?.stock ?? 0));
    return item && quantity > 0 ? [{ item, quantity }] : [];
  });
  const quantities = Object.fromEntries(
    entries.map(({ item, quantity }) => [item.id, quantity]),
  );
  const updateFilter = (key: string, value: string) => {
    setFilters((previous) => ({
      ...previous,
      [key]: value === all ? "" : value,
    }));
  };
  const changeQuantity = (item: CatalogProduct, delta: number, source: CartSource) => {
    const previous = quantities[item.id] ?? 0;
    const quantity = Math.max(
      0,
      Math.min(Math.floor(item.stock ?? 0), previous + delta),
    );
    activity?.cart(item.analytics_ref, previous, quantity, source);
    if (quantity > previous && rememberedField && preferenceKey) {
      const values = item.remembered_values ??
        (item.facets?.[rememberedField] ?? []).map((value) => "value:" + normalize(value));
      rememberFilterValues(preferenceKey, retentionMonths, values);
    }
    setBagProducts((current) => ({ ...current, [item.id]: item }));
    setBag((current) => {
      const updated = { ...current };
      if (quantity) updated[item.id] = quantity;
      else delete updated[item.id];
      return updated;
    });
    setNotice(
      quantity
        ? `${item.name}, ${quantity} na sacola`
        : `${item.name} removido da sacola`,
    );
  };
  const filtered = Boolean(term || likedOnly || Object.keys(selectedFacets).length);
  function favorite(id: string, group: string) {
    return {
      liked: customer.likes.includes(group),
      busy: customer.busy,
      toggle: () => {
        void customer.like(id, group)
          .then((updated) => { if (updated) setLikeRevision((current) => current + 1); })
          .catch(() => setNotice("Não foi possível atualizar a curtida. Tente novamente."));
      },
    };
  }
  function closeShared() {
    setShared(undefined);
    const url = new URL(window.location.href);
    url.searchParams.delete("produto");
    url.searchParams.delete("foto");
    window.history.replaceState(null, "", url);
  }
  const sharedItem = shared?.items[0];
  const sharedGroup = sharedItem && (sharedItem.group_id ? "group:" + sharedItem.group_id : "sku:" + sharedItem.id);
  const visibleChoices = (key: string, selected: readonly string[], canAdd = true) => {
    const compatible = new Set(availableOptions[key]?.map(({ value }) => value));
    return (options.get(key) ?? []).filter(
      ({ value }) => selected.includes(value) || (canAdd && compatible.has(value)),
    );
  };
  const count = entries.reduce((sum, { quantity }) => sum + quantity, 0);
  const total =
    entries.length && entries.every(({ item }) => item.price !== null)
      ? entries.reduce(
          (sum, { item, quantity }) => sum + (item.price ?? 0) * quantity,
          0,
        )
      : null;
  const bagHref =
    whatsapp && count
      ? whatsapp(
          [
            shop.greeting,
            "",
            ...entries.map(({ item, quantity }) => {
              const price = showPrices && item.price !== null ? ` · ${money(item.price)} por unidade` : "";
              return `${quantity} × ${description(item, quickField)}${price}`;
            }),
            ...(showPrices && total !== null ? [`Total estimado: ${money(total)}`] : []),
            "",
            "Podem confirmar a disponibilidade e os valores, por favor?",
          ].join("\n"),
        )
      : undefined;
  const primaryValues = primary ? options.get(primary) : undefined;
  const primaryChips =
    primary && primaryValues && primaryValues.length <= 6 && !filterGroups[primary]?.length
      ? visibleChoices(primary, [filters[primary]])
      : undefined;
  const groupsFor = (key: string, choices: FacetOption[]) => {
    const groups = filterGroups[key] ?? [];
    return filterGroupFields[key] ? groupByField(choices, groups) : groupChoices(choices, groups);
  };
  const menus = [
    ...(primary && primaryValues && !primaryChips ? [primary] : []),
    ...secondary,
  ].filter((key) => !multiFields.includes(key) && options.has(key));
  return (
    <Drawer open={bagOpen} onOpenChange={setBagOpen}>
      {header(
        <>
          <Button
            variant="ghost"
            className={`${s.headerControl} ${s.customerControl}`}
            aria-label={customerLabel}
            onClick={customer.prompt}
          >
            <Smartphone size={18} aria-hidden="true" />
            <span className={s.customerControlLabel}>{customerLabel}</span>
          </Button>
          {hasCustomer && (
            <Button
              variant="ghost"
              className={s.headerControl}
              aria-label="Curtidas"
              aria-pressed={likedOnly}
              onClick={() => setLikedOnly((value) => !value)}
            >
              <Heart size={18} fill={likedOnly ? "currentColor" : "none"} aria-hidden="true" />
              <span className={s.headerControlLabel}>Curtidas</span>
            </Button>
          )}
          {quickField && (
            <DrawerTrigger asChild>
              <Button
                variant="ghost"
                className={s.headerBag}
                aria-label={`Sacola (${count})`}
              >
                <ShoppingBag size={19} strokeWidth={1.7} aria-hidden="true" />
                <span className={s.headerBagLabel}>Sacola</span>
                <span className={s.headerCount} aria-hidden="true">
                  {count}
                </span>
              </Button>
            </DrawerTrigger>
          )}
        </>,
      )}
      {banner}
      <main id="catalog" className={s.catalog} aria-labelledby="catalog-title" tabIndex={-1}>
        <StorefrontPrivacy choice={privacy.choice} choose={privacy.choose} />
        <div className={showHeading ? s.catalogHeading : s.srOnly}>
          {intro && <p className={s.catalogIntro}>{intro}</p>}
          <h2 id="catalog-title" className={s.catalogTitle}>
            {heading || (showHeading ? "Catálogo" : "Produtos")}
            {emphasis && <> <em>{emphasis}</em></>}
          </h2>
        </div>
        {shop.products.length > 0 && (
          <div className={s.catalogToolbar}>
            <div className={s.catalogFilters}>
              {primary && primaryChips?.length ? (
                <SegmentedControl
                  className={s.primaryFilters}
                  label={shop.field_labels[primary]}
                  value={filters[primary] || ""}
                  allowEmpty
                  onValueChange={(value) => updateFilter(primary, value)}
                  options={primaryChips}
                />
              ) : null}
              <div className={s.filters} role="group" aria-label="Filtros do catálogo">
                <div className={s.search}>
                  <SearchField
                    label="Buscar produtos"
                    labelHidden
                    placeholder="Nome ou referência"
                    value={search}
                    maxLength={150}
                    onValueChange={setSearch}
                  />
                </div>
                {menus.map((key) => {
                  const choices = visibleChoices(key, [filters[key]]);
                  if (!choices.length) return null;
                  const groups = filterGroups[key]?.length ? groupsFor(key, choices) : undefined;
                  return (
                    <Select
                      key={key}
                      className={s.filterControl}
                      contentClassName={s.storeMenu}
                      contentStyle={style}
                      label={shop.field_labels[key]}
                      labelHidden
                      placeholder={shop.field_labels[key]}
                      value={filters[key] || ""}
                      onValueChange={(value) => updateFilter(key, value)}
                      options={[{ value: all, label: "Todos" }, ...(groups ? [] : choices)]}
                      groups={groups}
                    />
                  );
                })}
                {multiFields.map((key) => {
                  const active = multiFilters[key] ?? [];
                  const choices = visibleChoices(key, active, active.length < 24);
                  if (!choices.length) return null;
                  const name = multiLabels[key] ?? shop.field_labels[key];
                  return (
                    <MultiSelect
                      key={key}
                      className={s.filterControl}
                      contentClassName={s.storeMenu}
                      contentStyle={style}
                      label={name}
                      value={active}
                      groups={groupsFor(key, choices)}
                      onToggle={(value, checked) => {
                        setMultiFilters((current) => {
                          const selected = current[key] ?? [];
                          return { ...current, [key]: checked
                            ? [...new Set([...selected, value])]
                            : selected.filter((entry) => entry !== value) };
                        });
                        if (key === rememberedField && preferenceKey) {
                          rememberFilterValues(preferenceKey, retentionMonths, checked ? [value] : [], checked ? [] : [value]);
                        }
                      }}
                    />
                  );
                })}
                <Select
                  className={s.filterControl}
                  contentClassName={s.storeMenu}
                  contentStyle={style}
                  label="Ordenar"
                  labelHidden
                  placeholder="Ordenar"
                  value={sort}
                  onValueChange={(value) => setSort(value === "default" ? "" : value)}
                  options={showPrices ? sortOptions : sortOptions.slice(0, 3)}
                />
              </div>
            </div>
          </div>
        )}
        {replacing ? (
          <p className={s.more} role="status">Carregando produtos…</p>
        ) : failedPage === 1 ? (
          <div className={s.more}>
            <Alert tone="danger" title="Não foi possível carregar os produtos." />
            <Button variant="secondary" onClick={retry}>Tentar novamente</Button>
          </div>
        ) : groups.length || hasMore ? (
          <>
            <div className={s.products} aria-busy={pending || checkingPhotos} ref={grid}>
              {groups.map(({ id, items, images, visible }, index) => (
                <CatalogCard
                  key={id}
                  items={items}
                  images={images}
                  onPhotoUnavailable={photoUnavailable}
                  onCoverLoaded={coverLoaded}
                  coverLoaded={loadedCovers?.query === queryKey && loadedCovers.covers.get(id) === images[0]}
                  visible={visible}
                  onDetailChange={changeDetail}
                  group={id}
                  position={index + 1}
                  activity={activity}
                  favorite={favorite(items[0].id, id)}
                  field={quickField}
                  label={quickField ? shop.field_labels[quickField] : undefined}
                  bag={quantities}
                  onChange={changeQuantity}
                  whatsapp={whatsapp}
                  showPrices={showPrices}
                  focusedOption={Boolean(quickField && filters[quickField])}
                  editorial={editorial}
                  style={style}
                />
              ))}
            </div>
            {checkingPhotos && !groups.some(({ visible }) => visible) && (
              <p className={s.more} role="status">Carregando produtos…</p>
            )}
            {hasMore && (
              <div className={s.more} ref={sentinel}>
                {failedPage && (
                  <Alert tone="danger" title="Não foi possível carregar mais produtos." />
                )}
                <Button
                  variant="secondary"
                  loading={pending}
                  onClick={() => {
                    if (detailOpen.current) return;
                    setPausedCards(null);
                    if (failedPage) retry();
                    else more();
                  }}
                >
                  {failedPage ? "Tentar novamente" : pending ? "Carregando…" : "Ver mais produtos"}
                </Button>
              </div>
            )}
          </>
        ) : (
          <NothingHere
            title={
              filtered
                ? "Nenhum produto encontrado"
                : "Nenhum produto disponível"
            }
            description={
              filtered ? "Tente outra busca ou limpe os filtros." : ""
            }
            icon={<ShoppingBag aria-hidden="true" />}
            action={
              filtered ? (
                <Button
                  variant="secondary"
                  onClick={() => {
                    setFilters({});
                    setSearch("");
                    setMultiFilters({});
                    setLikedOnly(false);
                  }}
                >
                  Limpar filtros
                </Button>
              ) : undefined
            }
          />
        )}
        {!shop.products.length && (
          <Button variant="ghost" onClick={customer.prompt}>
            {customerLabel}
          </Button>
        )}
      </main>
      {shared && sharedItem && sharedGroup && (
        <CatalogCard
          items={shared.items}
          images={galleryImages(shared.items, unavailableImages)}
          onPhotoUnavailable={photoUnavailable}
          group={sharedGroup}
          position={1}
          field={quickField}
          label={quickField ? shop.field_labels[quickField] : undefined}
          bag={quantities}
          onChange={changeQuantity}
          whatsapp={whatsapp}
          showPrices={showPrices}
          focusedOption={false}
          editorial={editorial}
          style={style}
          favorite={favorite(sharedItem.id, sharedGroup)}
          shared={{ photo: shared.photo, onClose: closeShared }}
        />
      )}
      <StorefrontCustomerDialog identity={customer} style={style} />
      {quickField && count > 0 && (
        <div className={s.quickBag} role="group" aria-label="Resumo da sacola">
          <Button
            variant="ghost"
            className={s.quickReview}
            onClick={(event) => {
              quickTrigger.current = event.currentTarget;
              setBagOpen(true);
            }}
          >
            <ShoppingBag size={18} aria-hidden="true" />
            <span>
              <strong>Ver sacola ({count})</strong>
              {showPrices && (
                <small>{total === null ? "Sob consulta" : money(total)}</small>
              )}
            </span>
          </Button>
          {bagHref && <BagWhatsApp href={bagHref} onActivate={() => activity?.whatsapp("summary", entries.length)} />}
        </div>
      )}
      {quickField && (
        <BagContents
          entries={entries}
          field={quickField}
          onChange={changeQuantity}
          total={total}
          href={bagHref}
          showPrices={showPrices}
          style={style}
          quickTrigger={quickTrigger}
          editorial={editorial}
          activity={activity}
        />
      )}
      <span className={notice.startsWith("Não foi") || notice.startsWith("A peça") ? s.catalogNotice : s.srOnly} role="status">
        {notice}
      </span>
    </Drawer>
  );
}
