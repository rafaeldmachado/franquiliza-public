"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/arc/button/button";
import { SearchField } from "@/components/arc/search-field/search-field";
import { useResource } from "@/hooks/use-resource";
import type { Template } from "./crm-types";
import s from "./crm.module.css";

export function useTemplatePages(
  path: string | null,
  category?: "MARKETING" | "UTILITY",
) {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [navigation, setNavigation] = useState<{
    scope: string;
    cursors: string[];
  }>({ scope: "", cursors: [] });
  const scope = `${path}:${category ?? ""}:${query}`;
  const cursors = navigation.scope === scope ? navigation.cursors : [];
  useEffect(() => {
    const timer = setTimeout(() => setQuery(search.trim()), 250);
    return () => clearTimeout(timer);
  }, [search]);
  const params = new URLSearchParams({ search: query });
  if (category) {
    params.set("category", category);
    params.set("approved", "true");
  }
  const after = cursors.at(-1);
  if (after) params.set("after", after);
  const resource = useResource<{
    items: Template[];
    next_cursor: string | null;
  }>(path ? `${path}?${params}` : null);
  return {
    ...resource,
    search,
    setSearch,
    previous: cursors.length
      ? () => setNavigation({ scope, cursors: cursors.slice(0, -1) })
      : undefined,
    next: resource.data?.next_cursor
      ? () =>
          setNavigation({
            scope,
            cursors: [...cursors, resource.data!.next_cursor!],
          })
      : undefined,
  };
}

export function TemplateSearch({
  pages,
}: {
  pages: ReturnType<typeof useTemplatePages>;
}) {
  return (
    <div className={s.controls}>
      <SearchField
        label="Buscar modelos"
        labelHidden
        placeholder="Buscar modelos"
        value={pages.search}
        onValueChange={pages.setSearch}
      />
      {(pages.previous || pages.next) && (
        <>
          <Button
            variant="ghost"
            disabled={!pages.previous}
            onClick={pages.previous}
          >
            Modelos anteriores
          </Button>
          <Button variant="ghost" disabled={!pages.next} onClick={pages.next}>
            Mais modelos
          </Button>
        </>
      )}
    </div>
  );
}
