import { cache } from "react";
import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { Alert } from "@/components/arc/alert/alert";
import type { PublicStore } from "@/lib/storefront";
import { Storefront } from "./storefront";
import s from "./storefront.module.css";

type Props = { params: Promise<{ slug: string }> };
type StoreLoad = PublicStore | null | "updating-stock" | undefined;
const initialCatalogTimeoutMs = 15_000;

const loadStore = cache(async (slug: string): Promise<StoreLoad> => {
  try {
    const origin = process.env.API_URL || "http://localhost:8000";
    const response = await fetch(
      `${origin}/api/v1/public/stores/${encodeURIComponent(slug)}?page=1`,
      {
        cache: "no-store",
        signal: AbortSignal.timeout(initialCatalogTimeoutMs),
      },
    );
    if (response.status === 404) return null;
    if (response.status === 503) return "updating-stock";
    if (response.ok) return await response.json();
    console.warn("Storefront initial catalog unavailable", { slug, status: response.status });
  } catch (error) {
    console.warn("Storefront initial catalog unavailable", {
      slug,
      reason: error instanceof Error ? error.name : "unknown",
    });
  }
});

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const shop = await loadStore((await params).slug);
  const name = shop && shop !== "updating-stock" ? shop.name : undefined;
  return {
    title: name ?? "Vitrine Franquiliza",
    description: name
      ? `Catálogo e informações de contato da loja ${name}.`
      : undefined,
  };
}

export default async function StorePage({ params }: Props) {
  const shop = await loadStore((await params).slug);
  if (shop === null) notFound();
  if (!shop || shop === "updating-stock") {
    return (
      <main className={s.page}>
        <Alert tone="danger" title="Loja indisponível">
          {shop === "updating-stock"
            ? "Estamos atualizando nosso estoque. Volte em breve."
            : "Não foi possível carregar a loja. Recarregue a página."}
        </Alert>
      </main>
    );
  }
  return <Storefront shop={shop} />;
}
