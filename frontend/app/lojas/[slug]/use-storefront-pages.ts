"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { CatalogProduct, PublicStore, StorefrontPage } from "@/lib/storefront";

export function storefrontApi(slug: string, params: URLSearchParams) {
  return `/api/v1/public/stores/${encodeURIComponent(slug)}?${params}`;
}

function appendVariants(previous: CatalogProduct[], next: CatalogProduct[]) {
  return [...new Map([...previous, ...next].map((item) => [item.id, item])).values()];
}

export function useStorefrontPages(shop: PublicStore, query: string, customerToken?: string) {
  const [catalog, setCatalog] = useState<{
    query: string | null;
    products: CatalogProduct[];
    nextPage: number | null;
    options: StorefrontPage["facet_options"];
  }>({
    query: "",
    products: shop.products,
    nextPage: shop.next_page,
    options: shop.facet_options,
  });
  const [failure, setFailure] = useState<{ query: string; page: number }>();
  const [pending, setPending] = useState(false);
  const active = useRef<{ controller: AbortController; page: number } | null>(null);
  const previousQuery = useRef("");

  const load = useCallback(async (requestQuery: string, page: number) => {
    if (active.current) return;
    const controller = new AbortController();
    active.current = { controller, page };
    setPending(true);
    setFailure(undefined);
    try {
      const params = new URLSearchParams(requestQuery);
      params.set("page", String(page));
      const response = await fetch(storefrontApi(shop.slug, params), {
        signal: controller.signal,
        cache: "no-store",
        headers: params.has("liked") && customerToken ? { "X-Storefront-Customer": customerToken } : undefined,
      });
      if (!response.ok) throw new Error("Catálogo indisponível");
      const result: StorefrontPage = await response.json();
      if (!controller.signal.aborted) {
        setCatalog((current) => ({
          query: requestQuery,
          products: page === 1
            ? result.products
            : appendVariants(current.products, result.products),
          nextPage: result.next_page,
          options: page === 1 ? result.facet_options : current.options,
        }));
      }
    } catch {
      if (!controller.signal.aborted) setFailure({ query: requestQuery, page });
    } finally {
      if (active.current?.controller === controller) {
        active.current = null;
        setPending(false);
      }
    }
  }, [shop.slug, customerToken]);

  useEffect(() => {
    let timer: number | undefined;
    if (previousQuery.current !== query) {
      const searchChanged =
        new URLSearchParams(previousQuery.current).get("q") !== new URLSearchParams(query).get("q");
      previousQuery.current = query;
      setCatalog((current) => ({ ...current, query: null, products: [], nextPage: null }));
      setFailure(undefined);
      setPending(false);
      if (searchChanged) timer = window.setTimeout(() => void load(query, 1), 250);
      else void load(query, 1);
    }
    return () => {
      window.clearTimeout(timer);
      active.current?.controller.abort();
      active.current = null;
    };
  }, [query, load]);

  const ready = catalog.query === query;
  const failedPage = failure?.query === query ? failure.page : undefined;
  const nextPage = ready ? catalog.nextPage : null;
  const more = useCallback(() => {
    if (nextPage !== null) void load(query, nextPage);
  }, [load, nextPage, query]);

  const cancelMore = useCallback(() => {
    if (active.current && active.current.page > 1) {
      active.current.controller.abort();
      active.current = null;
      setPending(false);
    }
  }, []);

  return {
    cancelMore,
    ready,
    options: catalog.options,
    products: ready ? catalog.products : [],
    replacing: !ready && failedPage === undefined,
    pending: pending && ready,
    failedPage,
    hasMore: nextPage !== null,
    more,
    retry: () => {
      if (failedPage !== undefined) void load(query, failedPage);
    },
  };
}
