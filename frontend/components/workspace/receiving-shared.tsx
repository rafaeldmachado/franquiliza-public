"use client";

import { useState } from "react";
import { Check, CircleHelp, Clock, TriangleAlert } from "lucide-react";
import { Badge, type BadgeTone } from "@/components/arc/badge/badge";
import { Button } from "@/components/arc/button/button";
import { Input } from "@/components/arc/input/input";
import { Select } from "@/components/arc/select/select";
import { useResource } from "@/hooks/use-resource";
import { LoadState } from "./ui";
import {
  type EvidenceStatus,
  type ParcelStatus,
  type Product,
  type QuantityStatus,
  codeTypes,
} from "./receiving-types";
import s from "./receiving.module.css";

const states = {
  match: { label: "Conforme", tone: "success", icon: Check },
  short: { label: "Falta", tone: "danger", icon: TriangleAlert },
  excess: { label: "Excesso", tone: "warning", icon: TriangleAlert },
  pending: { label: "Aguardando", tone: "neutral", icon: Clock },
  unverified: { label: "Não verificado", tone: "neutral", icon: CircleHelp },
  mismatch: { label: "Divergente", tone: "danger", icon: TriangleAlert },
  counted: { label: "Contado", tone: "info", icon: Clock },
  flagged: { label: "Sinalizado", tone: "warning", icon: TriangleAlert },
  accepted: { label: "Aceito", tone: "success", icon: Check },
  rejected: { label: "Recusado", tone: "danger", icon: TriangleAlert },
} satisfies Record<
  QuantityStatus | EvidenceStatus | ParcelStatus,
  { label: string; tone: BadgeTone; icon: typeof Check }
>;

export function ReceivingStatus({ value }: { value: keyof typeof states }) {
  const { label, tone, icon: Icon } = states[value];
  return (
    <Badge
      className={s.status}
      tone={tone}
      icon={<Icon size={14} aria-hidden />}
    >
      {label}
    </Badge>
  );
}

export function ProductLabel({ product }: { product: Product }) {
  return (
    <span className={s.details}>
      <span>{product.name}</span>
      <small>
        {product.code} · {product.unit}
      </small>
    </span>
  );
}

export function ProductPicker({
  path,
  products,
  value,
  onChange,
}: {
  path: string;
  products: Product[];
  value: Product | null;
  onChange: (product: Product) => void;
}) {
  const [code, setCode] = useState("");
  const [kind, setKind] = useState("sku");
  const [lookup, setLookup] = useState("");
  const found = useResource<Product[]>(
    lookup ? path + "/products?" + lookup : null,
  );
  const available = new Map(
    products.map((product) => [product.product_id, product]),
  );
  for (const product of found.data ?? []) {
    if (!available.has(product.product_id))
      available.set(product.product_id, product);
  }
  if (value && !available.has(value.product_id))
    available.set(value.product_id, value);

  return (
    <div className={s.compact}>
      <div className={s.fields}>
        <Select
          label="Tipo de código"
          options={codeTypes}
          value={kind}
          onValueChange={setKind}
        />
        <Input
          label="Código exato no catálogo"
          value={code}
          maxLength={160}
          onChange={(event) => setCode(event.target.value)}
        />
        <div>
          <Button
            variant="secondary"
            disabled={!code.trim()}
            loading={found.loading}
            onClick={() => {
              const next = new URLSearchParams({
                code: code.trim(),
                code_type: kind,
              }).toString();
              if (next === lookup) void found.reload();
              else setLookup(next);
            }}
          >
            Buscar produto
          </Button>
        </div>
      </div>
      <LoadState
        error={found.error}
        loading={found.loading}
        retry={found.reload}
      >
        {found.data?.length === 0 && (
          <p role="status">Nenhum produto encontrado com este código.</p>
        )}
        {(found.data?.length ?? 0) > 1 && (
          <p role="status">
            Mais de um produto usa este código. Confira o ID antes de escolher.
          </p>
        )}
      </LoadState>
      <Select
        label="Produto"
        value={value?.product_id ?? ""}
        placeholder="Selecione o produto"
        options={Array.from(available.values(), (product) => ({
          value: product.product_id,
          label: `${product.name} · ${product.code} · ID ${product.product_id}`,
        }))}
        onValueChange={(id) => {
          const product = available.get(id);
          if (product) onChange(product);
        }}
      />
    </div>
  );
}
