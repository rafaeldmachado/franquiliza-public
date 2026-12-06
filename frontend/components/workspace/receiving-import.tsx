"use client";

import { useState } from "react";
import { FileSpreadsheet, PackageSearch } from "lucide-react";
import { Alert } from "@/components/arc/alert/alert";
import { Button } from "@/components/arc/button/button";
import { Input } from "@/components/arc/input/input";
import { SearchField } from "@/components/arc/search-field/search-field";
import { Select } from "@/components/arc/select/select";
import { SortableDataTable } from "@/components/arc/sortable-data-table/sortable-data-table";
import { useMutation, useResource } from "@/hooks/use-resource";
import { api } from "@/lib/api";
import { ProductLabel } from "./receiving-shared";
import {
  type SheetPreview,
  type Source,
  type SourceOrder,
  codeTypes,
  quantity,
  shortDate,
  upload,
} from "./receiving-types";
import { LoadState, NothingHere, Section } from "./ui";
import s from "./receiving.module.css";

type Props = { path: string; onCreated: (id: string) => Promise<void> };

export function NewOrder({ path, onCreated }: Props) {
  const sources = useResource<Source[]>(path + "/sources");
  const [source, setSource] = useState("");
  const [mode, setMode] = useState("erp");
  const connectionId = source || sources.data?.[0]?.id;
  const sourcePath =
    connectionId && path + "/sources/" + encodeURIComponent(connectionId);
  return (
    <Section title="Nova conferência">
      <LoadState
        error={sources.error}
        loading={sources.loading}
        retry={sources.reload}
      >
        {!sourcePath ? (
          <NothingHere
            icon={<PackageSearch />}
            title="Conexão Varejonline indisponível"
            description="Conecte uma filial em Integrações para consultar pedidos e vincular produtos do catálogo."
          />
        ) : (
          <div className={s.stack}>
            <div className={s.fields}>
              <Select
                label="Origem do pedido"
                value={mode}
                onValueChange={setMode}
                options={[
                  { value: "erp", label: "Pedido de compra do Varejonline" },
                  { value: "sheet", label: "Planilha do pedido" },
                ]}
              />
              {(sources.data?.length ?? 0) > 1 && (
                <Select
                  label="Conexão Varejonline"
                  value={connectionId}
                  options={sources.data!.map((connection) => ({
                    value: connection.id,
                    label: `Filial ${connection.branch}`,
                  }))}
                  onValueChange={setSource}
                />
              )}
            </div>
            {mode === "erp" ? (
              <ErpOrder
                key={sourcePath}
                path={sourcePath}
                onCreated={onCreated}
              />
            ) : (
              <SheetOrder
                key={sourcePath}
                path={sourcePath}
                onCreated={onCreated}
              />
            )}
          </div>
        )}
      </LoadState>
    </Section>
  );
}

function ErpOrder({ path, onCreated }: Props) {
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const orders = useResource<SourceOrder[]>(
    path + "/orders?" + new URLSearchParams({ q: query }),
  );
  const [selected, setSelected] = useState("");
  const request: typeof api = async (url, init) => {
    const result = await api(url, init);
    await onCreated(result.id);
    return result;
  };
  const create = useMutation(async () => {}, request);
  return (
    <div className={s.stack}>
      <form
        className={s.actions}
        onSubmit={(event) => {
          event.preventDefault();
          setSelected("");
          if (query === search.trim()) void orders.reload();
          else setQuery(search.trim());
        }}
      >
        <div className={s.grow}>
          <SearchField
            label="Buscar pedido no Varejonline"
            labelHidden
            placeholder="Número ou referência do pedido"
            maxLength={160}
            value={search}
            onValueChange={setSearch}
          />
        </div>
        <Button type="submit" variant="secondary">
          Buscar
        </Button>
      </form>
      <LoadState
        error={orders.error}
        loading={orders.loading}
        retry={orders.reload}
      >
        {orders.data?.length === 0 && (
          <NothingHere
            icon={<PackageSearch />}
            title="Nenhum pedido de compra encontrado"
            description="Confira a busca e a sincronização de Pedidos de compra em Saúde das integrações ou importe uma planilha."
          />
        )}
        {!!orders.data?.length && (
          <Select
            label="Pedido de compra"
            placeholder="Selecione um pedido"
            value={selected}
            options={orders.data.map((order) => ({
              value: order.id,
              label: [
                order.number,
                order.supplier,
                shortDate(order.date),
                order.status,
              ]
                .filter(Boolean)
                .join(" · "),
            }))}
            onValueChange={(id) => {
              setSelected(id);
              create.clear();
            }}
          />
        )}
      </LoadState>
      {create.error && (
        <Alert tone="danger" title="Não foi possível selecionar o pedido">
          {create.error}
        </Alert>
      )}
      {selected && (
        <div>
          <Button
            loading={create.pending}
            onClick={() => {
              void create.execute(
                path + "/orders/" + encodeURIComponent(selected),
              );
            }}
          >
            Usar pedido de compra
          </Button>
        </div>
      )}
    </div>
  );
}

const columnNames = [
  ["code", "Coluna de produto"],
  ["quantity", "Coluna de quantidade"],
  ["unit_column", "Coluna de unidade"],
] as const;
const templateHeaders = ["produto", "quantidade", "unidade"];

function SheetOrder({ path, onCreated }: Props) {
  const [file, setFile] = useState<File>();
  const [sheet, setSheet] = useState("0");
  const [reference, setReference] = useState("");
  const [type, setType] = useState("sku");
  const [columns, setColumns] = useState(["", "", ""]);
  const [layout, setLayout] = useState<SheetPreview>();
  const [preview, setPreview] = useState<SheetPreview>();
  const [pending, setPending] = useState("");
  const [error, setError] = useState("");

  async function read(
    file: File,
    sheet: string,
    action: "layout" | "preview" | "save",
  ) {
    setPending(action);
    setError("");
    const params = new URLSearchParams({ sheet, code_type: type });
    if (action !== "layout") {
      columns.forEach((column, index) =>
        params.set(columnNames[index][0], column),
      );
    }
    if (action === "save") params.set("reference", reference.trim());
    try {
      const endpoint = action === "save" ? "/sheet?" : "/sheet/preview?";
      const result = await upload(
        path + endpoint + params,
        file,
        "application/octet-stream",
      );
      if (action === "save") return await onCreated(result.id);
      if (action === "preview") setPreview(result);
      else {
        setLayout(result);
        setColumns(
          templateHeaders.map((name) => {
            const matches = (result as SheetPreview).headers.flatMap(
              (header, index) =>
                header?.toLowerCase() === name ? [String(index)] : [],
            );
            return matches.length === 1 ? matches[0] : "";
          }),
        );
      }
    } catch (error) {
      setError((error as Error).message);
    } finally {
      setPending("");
    }
  }

  const mapped = columns.every(Boolean);
  const columnOptions =
    layout?.headers.map((header, index) => {
      const sample = layout.sample.find((row) => row[index])?.[index];
      return {
        value: String(index),
        label: `${index + 1} · ${(header || "Sem título").slice(0, 80)}${sample ? " · " + sample.slice(0, 45) : ""}`,
      };
    }) ?? [];
  return (
    <div className={s.stack}>
      <div className={s.fields}>
        <Input
          label="Arquivo do pedido"
          type="file"
          accept=".csv,.xlsx"
          disabled={!!pending}
          onChange={(event) => {
            const next = event.target.files?.[0];
            setFile(next);
            setLayout(undefined);
            setPreview(undefined);
            setError("");
            setSheet("0");
            if (next) void read(next, "0", "layout");
          }}
        />
        <Input
          label="Referência do pedido"
          value={reference}
          maxLength={160}
          onChange={(event) => setReference(event.target.value)}
        />
      </div>
      <div>
        <a className={s.download} href="/modelo-pedido.csv" download>
          <FileSpreadsheet size={16} aria-hidden /> Baixar modelo CSV
        </a>
      </div>
      {layout && (
        <div className={s.fields}>
          {layout.sheets.length > 1 && (
            <Select
              label="Aba da planilha"
              value={sheet}
              disabled={!!pending}
              options={layout.sheets.map((name, index) => ({
                value: String(index),
                label: name,
              }))}
              onValueChange={(next) => {
                setSheet(next);
                setPreview(undefined);
                setColumns(["", "", ""]);
                if (file) void read(file, next, "layout");
              }}
            />
          )}
          <Select
            label="Identificador de produto na planilha"
            value={type}
            options={codeTypes}
            disabled={!!pending}
            onValueChange={(next) => {
              setType(next);
              setPreview(undefined);
            }}
          />
          {columnNames.map(([name, label], index) => (
            <Select
              key={name}
              label={label}
              placeholder="Selecione a coluna"
              value={columns[index]}
              options={columnOptions}
              disabled={!!pending}
              onValueChange={(next) => {
                setColumns((previous) =>
                  previous.map((value, position) =>
                    index === position ? next : value,
                  ),
                );
                setPreview(undefined);
              }}
            />
          ))}
        </div>
      )}
      {layout && !layout.headers.length && (
        <Alert tone="warning" title="Confira a aba da planilha">
          {layout.issues[0]?.message}
        </Alert>
      )}
      {error && (
        <Alert
          tone="danger"
          title="Não foi possível ler ou importar a planilha"
        >
          {error}
        </Alert>
      )}
      {preview && (
        <div className={s.compact} role="status">
          {preview.issues.length > 0 && (
            <Alert
              tone="warning"
              title="Corrija o mapeamento antes de importar"
            >
              <ul className={s.issues}>
                {preview.issues.slice(0, 20).map(({ row, message }, index) => (
                  <li key={index}>
                    {row ? `Linha ${row} · ` : ""}
                    {message}
                  </li>
                ))}
                {preview.issues.length > 20 && (
                  <li>Mais {preview.issues.length - 20} problemas.</li>
                )}
              </ul>
            </Alert>
          )}
          {preview.items.length > 0 && (
            <SortableDataTable
              caption="Prévia do pedido"
              rowKey="row"
              rows={preview.items}
              columns={[
                { key: "row", label: "Linha", numeric: true },
                {
                  key: "name",
                  label: "Produto e unidade",
                  render: (_, item) => <ProductLabel product={item} />,
                },
                {
                  key: "quantity",
                  label: "Quantidade",
                  numeric: true,
                  render: (_, row) => quantity(row.quantity),
                },
              ]}
            />
          )}
          {preview.issues.length === 0 && (
            <p>
              {preview.items.length === 1
                ? "1 linha pronta para importar."
                : `${preview.items.length} linhas prontas para importar.`}
            </p>
          )}
        </div>
      )}
      {layout && file && (
        <div className={s.actions}>
          <Button
            variant="secondary"
            disabled={!mapped || !!pending}
            loading={pending === "preview"}
            onClick={() => {
              void read(file, sheet, "preview");
            }}
          >
            Verificar mapeamento
          </Button>
          {preview?.issues.length === 0 && (
            <Button
              disabled={!reference.trim() || !!pending}
              loading={pending === "save"}
              onClick={() => {
                void read(file, sheet, "save");
              }}
            >
              Importar pedido
            </Button>
          )}
        </div>
      )}
      {pending === "layout" && (
        <p role="status">Lendo as colunas da planilha…</p>
      )}
    </div>
  );
}
