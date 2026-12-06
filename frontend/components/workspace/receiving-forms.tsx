"use client";

import { useState } from "react";
import { Button } from "@/components/arc/button/button";
import { DatePicker } from "@/components/arc/date-picker/date-picker";
import { Input } from "@/components/arc/input/input";
import { Select } from "@/components/arc/select/select";
import { ProductLabel, ProductPicker } from "./receiving-shared";
import {
  type Count,
  type InvoiceItem,
  type Parcel,
  type Product,
  type Run,
  type Terms,
  productKey,
  quantity,
} from "./receiving-types";
import { dateValue } from "./types";
import s from "./receiving.module.css";

type FormProps = {
  path: string;
  sourcePath: string;
  products: Product[];
  run: Run;
  pending: boolean;
  onClose: () => void;
};

export function MappingForm({
  path,
  sourcePath,
  products,
  item,
  run,
  pending,
  onClose,
}: FormProps & { item: InvoiceItem }) {
  const [product, setProduct] = useState<Product | null>(item.mapping);
  const [factor, setFactor] = useState(item.mapping?.factor ?? "");
  const differs = !!product && product.unit !== item.unit;
  async function save(clear = false) {
    if (
      await run(
        path + "/items/" + item.line,
        {
          product_id: clear ? null : product?.product_id,
          factor: !clear && differs ? factor : null,
        },
        "PUT",
      )
    )
      onClose();
  }
  return (
    <div className={s.group}>
      <h4>
        Vincular {item.code} · {item.name}
      </h4>
      <ProductPicker
        path={sourcePath}
        products={products}
        value={product}
        onChange={(value) => {
          if (value.product_id !== product?.product_id) setFactor("");
          setProduct(value);
        }}
      />
      {differs && (
        <Input
          label={`Quantas ${product.unit} equivalem a 1 ${item.unit} da NF-e?`}
          inputMode="decimal"
          value={factor}
          maxLength={30}
          onChange={(event) => setFactor(event.target.value)}
        />
      )}
      <div className={s.actions}>
        <Button
          loading={pending}
          disabled={!product?.unit || (differs && !factor.trim())}
          onClick={() => void save()}
        >
          Salvar vínculo
        </Button>
        {item.mapping && (
          <Button
            variant="secondary"
            disabled={pending}
            onClick={() => void save(true)}
          >
            Remover vínculo
          </Button>
        )}
        <Button variant="ghost" disabled={pending} onClick={onClose}>
          Cancelar
        </Button>
      </div>
    </div>
  );
}

export function ParcelForm({
  path,
  sourcePath,
  products,
  parcel,
  run,
  pending,
  onClose,
}: FormProps & { parcel?: Parcel }) {
  const [label, setLabel] = useState(parcel?.label ?? "");
  const [items, setItems] = useState<Count[]>(parcel?.items ?? []);
  const [product, setProduct] = useState<Product | null>(null);
  const [manual, setManual] = useState(false);
  const [code, setCode] = useState("");
  const [measure, setMeasure] = useState("");
  const [count, setCount] = useState("");
  const [issue, setIssue] = useState("");
  const selected = manual
    ? {
        product_id: "unmapped:" + code.trim(),
        code: code.trim(),
        name: "Produto sem vínculo",
        unit: measure.trim().toUpperCase(),
      }
    : product;
  function add() {
    if (!selected) return;
    if (
      !/^[0-9]{1,12}(?:[,.][0-9]{1,8})?$/.test(count.trim()) ||
      Number(count.replace(",", ".")) <= 0
    ) {
      setIssue("Informe uma quantidade positiva sem separador de milhar.");
      return;
    }
    if (items.some((row) => productKey(row) === productKey(selected))) {
      setIssue(
        "Remova a contagem anterior deste produto antes de adicioná-lo novamente.",
      );
      return;
    }
    setItems([...items, { ...selected, quantity: count }]);
    setCount("");
    setIssue("");
    setCode("");
  }
  async function save() {
    const saved = await run(path + "/parcels", {
      label,
      items: items.map((row) => ({
        ...(row.product_id.startsWith("unmapped:")
          ? { code: row.code }
          : { product_id: row.product_id }),
        unit: row.unit,
        quantity: row.quantity,
      })),
      replaces: parcel?.id,
      version: parcel?.version,
    });
    if (saved) onClose();
  }
  return (
    <div className={s.group}>
      <h4>{parcel ? "Corrigir contagem" : "Contar volume"}</h4>
      <Input
        label="Identificador do volume"
        value={label}
        maxLength={160}
        readOnly={!!parcel}
        onChange={(event) => setLabel(event.target.value)}
        placeholder="Etiqueta ou número de rastreio"
      />
      {manual ? (
        <div className={s.fields}>
          <Input
            label="Código observado"
            value={code}
            maxLength={160}
            onChange={(event) => setCode(event.target.value)}
          />
          <Input
            label="Unidade observada"
            value={measure}
            maxLength={30}
            onChange={(event) => setMeasure(event.target.value)}
          />
        </div>
      ) : (
        <ProductPicker
          path={sourcePath}
          products={products}
          value={product}
          onChange={setProduct}
        />
      )}
      <div>
        <Button
          variant="ghost"
          onClick={() => {
            setManual(!manual);
            setIssue("");
          }}
        >
          {manual ? "Selecionar do catálogo" : "Registrar produto sem vínculo"}
        </Button>
      </div>
      <div className={s.fields}>
        <Input
          label={`Quantidade contada${selected?.unit ? " (" + selected.unit + ")" : ""}`}
          value={count}
          inputMode="decimal"
          maxLength={30}
          onChange={(event) => setCount(event.target.value)}
          error={issue}
        />
        <div>
          <Button
            variant="secondary"
            disabled={!selected?.code || !selected.unit || !count.trim()}
            onClick={add}
          >
            Adicionar item contado
          </Button>
        </div>
      </div>
      {items.map((item) => (
        <div key={productKey(item)} className={s.toolbar}>
          <ProductLabel product={item} />
          <div className={s.actions}>
            <span>{quantity(item.quantity)}</span>
            <Button
              variant="ghost"
              aria-label={`Remover contagem de ${item.code}`}
              onClick={() =>
                setItems(
                  items.filter((row) => productKey(row) !== productKey(item)),
                )
              }
            >
              Remover
            </Button>
          </div>
        </div>
      ))}
      <div className={s.actions}>
        <Button
          loading={pending}
          disabled={!items.length || !label.trim()}
          onClick={() => void save()}
        >
          Salvar contagem
        </Button>
        <Button variant="ghost" disabled={pending} onClick={onClose}>
          Cancelar
        </Button>
      </div>
    </div>
  );
}

export function TermsForm({
  invoicePath,
  terms,
  run,
  pending,
  onClose,
}: {
  invoicePath: string;
  terms: Terms | null;
  run: Run;
  pending: boolean;
  onClose: () => void;
}) {
  const [entries, setEntries] = useState(() =>
    (terms?.installments ?? []).map((item, index) => ({
      id: index,
      mode: item.due ? "date" : item.days !== null ? "interval" : "amount",
      due: item.due,
      days: item.days?.toString() ?? "",
      amount: item.amount ?? "",
    })),
  );
  const [total, setTotal] = useState(terms?.total ?? "");
  const [nextId, setNextId] = useState(entries.length);
  const valid = entries.every((row) =>
    row.mode === "date"
      ? row.due
      : row.mode === "interval"
        ? /^[0-9]{1,4}$/.test(row.days)
        : row.amount.trim(),
  );
  function update(id: number, changes: Partial<(typeof entries)[number]>) {
    setEntries(
      entries.map((row) => (row.id === id ? { ...row, ...changes } : row)),
    );
  }
  async function save() {
    if (
      await run(
        invoicePath + "/terms",
        {
          total: total.trim() || null,
          installments: entries.map((row) => ({
            due: row.mode === "date" ? row.due : null,
            days: row.mode === "interval" ? Number(row.days) : null,
            amount: row.amount.trim() || null,
          })),
        },
        "PUT",
      )
    )
      onClose();
  }
  return (
    <div className={s.group}>
      <h4>Condições acordadas para esta nota</h4>
      <Input
        label="Total acordado das parcelas (R$)"
        value={total}
        inputMode="decimal"
        maxLength={30}
        onChange={(event) => setTotal(event.target.value)}
      />
      {entries.map((row, index) => (
        <div className={s.fields} key={row.id}>
          <Select
            label={`Parcela ${index + 1}`}
            value={row.mode}
            onValueChange={(mode) => update(row.id, { mode })}
            options={[
              { value: "date", label: "Data de vencimento" },
              { value: "interval", label: "Dias após a emissão" },
              { value: "amount", label: "Somente valor" },
            ]}
          />
          {row.mode === "date" && (
            <DatePicker
              label="Vencimento acordado"
              locale="pt-BR"
              placeholder="Selecione a data"
              value={row.due ? new Date(row.due + "T12:00:00") : undefined}
              onChange={(value) =>
                update(row.id, { due: value ? dateValue(value) : null })
              }
            />
          )}
          {row.mode === "interval" && (
            <Input
              label="Dias após a emissão"
              inputMode="numeric"
              maxLength={4}
              value={row.days}
              onChange={(event) => update(row.id, { days: event.target.value })}
            />
          )}
          <Input
            label="Valor acordado (R$)"
            inputMode="decimal"
            maxLength={30}
            value={row.amount}
            onChange={(event) => update(row.id, { amount: event.target.value })}
          />
          <div>
            <Button
              variant="ghost"
              aria-label={`Remover parcela ${index + 1}`}
              onClick={() =>
                setEntries(entries.filter((entry) => entry.id !== row.id))
              }
            >
              Remover parcela
            </Button>
          </div>
        </div>
      ))}
      <div className={s.actions}>
        <Button
          variant="secondary"
          disabled={entries.length >= 120 || pending}
          onClick={() => {
            setEntries([
              ...entries,
              { id: nextId, mode: "interval", due: null, days: "", amount: "" },
            ]);
            setNextId(nextId + 1);
          }}
        >
          Adicionar parcela acordada
        </Button>
        <Button loading={pending} disabled={!valid} onClick={() => void save()}>
          Salvar condições
        </Button>
        <Button variant="ghost" disabled={pending} onClick={onClose}>
          Cancelar
        </Button>
      </div>
    </div>
  );
}
