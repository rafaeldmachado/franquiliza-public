"use client";

import { useState } from "react";
import { Button } from "@/components/arc/button/button";
import { Select } from "@/components/arc/select/select";
import { Input } from "@/components/arc/input/input";
import { api } from "@/lib/api";
import { useMutation, useResource } from "@/hooks/use-resource";
import { LoadState, SaveState, Section } from "./ui";
import { formatDate, type Store } from "./types";
import s from "./workspace.module.css";

type PhotoTarget = { id: string; name: string; sku?: string; reference?: string; source_id: string };

export function StorefrontPhotoLink({ store }: { store: Store }) {
  const base = `/stores/${encodeURIComponent(store.id)}`;
  const [search, setSearch] = useState("");
  const [product, setProduct] = useState("");
  const targets = useResource<{ products: PhotoTarget[]; next_after: string | null }>(
    search ? base + "/storefront/assets?" + new URLSearchParams({ q: search }) : null,
  );
  const mutation = useMutation(targets.reload);
  const options = (targets.data?.products ?? []).map((item) => ({
    value: item.id,
    label: `${item.name} · ${item.sku || item.reference || item.source_id}`,
  }));

  return (
    <Section title="Imagem por URL" description="A vitrine guarda uma cópia da imagem de uma origem autorizada.">
      <form className={s.actions} onSubmit={(event) => {
        event.preventDefault();
        setSearch(String(new FormData(event.currentTarget).get("product") ?? "").trim());
        setProduct("");
        mutation.clear();
      }}>
        <Input name="product" label="SKU, referência ou nome" maxLength={150} required />
        <Button type="submit" variant="secondary" loading={targets.loading} disabled={mutation.pending}>Buscar produto</Button>
      </form>
      <LoadState error={targets.error} loading={targets.loading} retry={targets.reload}>
        {targets.data && (options.length > 0 ? (
          <form className={s.form} onSubmit={async (event) => {
            event.preventDefault();
            if (!product) return;
            const url = new FormData(event.currentTarget).get("photo");
            await mutation.execute(`${base}/products/${encodeURIComponent(product)}/image/link`, { url }, "PUT");
          }}>
            <div className={s.formFields}>
              <Select label="Produto" placeholder="Selecione o produto" options={options}
                value={product} onValueChange={(id) => { setProduct(id); mutation.clear(); }}
                disabled={mutation.pending} />
              <Input name="photo" type="url" label="URL HTTPS da imagem" maxLength={2048}
                onChange={mutation.clear} required />
            </div>
            {targets.data.next_after && <p>Refine a busca para localizar o SKU exato.</p>}
            <div className={s.actions}>
              <Button type="submit" disabled={!product} loading={mutation.pending}>Salvar imagem</Button>
            </div>
          </form>
        ) : <p role="status">Nenhum produto encontrado.</p>)}
      </LoadState>
      <SaveState {...mutation} />
    </Section>
  );
}

export function StorefrontAgent({ store }: { store: Store }) {
  const base = `/stores/${encodeURIComponent(store.id)}/storefront`;
  const path = base + "/key";
  const r = useResource<{ expires_at: string | null }>(path);
  const [token, setToken] = useState("");
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);

  async function changeKey(method: "POST" | "DELETE") {
    setPending(true);
    setError("");
    try {
      const result = await api(path, { method });
      setToken(result.token ?? "");
      setCopied(false);
      await r.reload();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending(false);
    }
  }

  return (
    <Section
      title="Imagens por agente local"
      description="A chave vale por 24 horas e dá acesso aos produtos e às imagens desta loja. Gerar outra chave invalida a anterior."
    >
      <LoadState
        error={r.error}
        loading={!r.data && r.loading}
        retry={r.reload}
      >
        {r.data && (
          <>
            <Input
              label="API de imagens desta loja"
              value={"/api/v1" + base + "/assets"}
              readOnly
            />
            <p>
              {r.data.expires_at
                ? `Chave ativa até ${formatDate(r.data.expires_at)}.`
                : "Nenhuma chave ativa."}
            </p>
            <SaveState error={error} saved={false} />
            <div className={s.actions}>
              <Button
                variant="secondary"
                onClick={() => void changeKey("POST")}
                loading={pending}
              >
                {r.data.expires_at ? "Substituir chave" : "Gerar chave"}
              </Button>
              {r.data.expires_at && (
                <Button
                  variant="ghost"
                  onClick={() => void changeKey("DELETE")}
                  disabled={pending}
                >
                  Revogar chave
                </Button>
              )}
            </div>
            {token && (
              <>
                <Input
                  label="Chave de imagens"
                  description="Copie a chave agora. Ela desaparece ao sair da página."
                  value={token}
                  autoComplete="off"
                  readOnly
                />
                <div className={s.actions}>
                  <Button
                    variant="secondary"
                    onClick={async () => {
                      try {
                        await navigator.clipboard.writeText(token);
                        setCopied(true);
                        setError("");
                      } catch {
                        setError(
                          "Selecione a chave no campo e copie manualmente.",
                        );
                      }
                    }}
                  >
                    Copiar chave
                  </Button>
                  {copied && <span role="status">Chave copiada</span>}
                </div>
              </>
            )}
          </>
        )}
      </LoadState>
    </Section>
  );
}
