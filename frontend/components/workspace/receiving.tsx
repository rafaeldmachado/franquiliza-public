"use client";

import { useState } from "react";
import { FileText, PackageSearch } from "lucide-react";
import { Alert } from "@/components/arc/alert/alert";
import { Badge } from "@/components/arc/badge/badge";
import { Button } from "@/components/arc/button/button";
import { Input } from "@/components/arc/input/input";
import { SearchField } from "@/components/arc/search-field/search-field";
import { Select } from "@/components/arc/select/select";
import { SortableDataTable } from "@/components/arc/sortable-data-table/sortable-data-table";
import { useMutation, useResource } from "@/hooks/use-resource";
import { NewOrder } from "./receiving-import";
import { ReceivingInvoice } from "./receiving-invoice";
import { ProductLabel, ReceivingStatus } from "./receiving-shared";
import {
  type OrderDetail,
  type OrderSummary,
  type Product,
  productKey,
  quantity,
  upload,
} from "./receiving-types";
import { can, type Store } from "./types";
import {
  ConfirmDialog,
  LoadState,
  NothingHere,
  PageHeading,
  SaveState,
  Section,
} from "./ui";
import s from "./receiving.module.css";

export function Receiving({ store }: { store: Store }) {
  const path = `/stores/${encodeURIComponent(store.id)}/receiving`;
  const [orderId, setOrderId] = useState("");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [creating, setCreating] = useState(false);
  const orders = useResource<OrderSummary[]>(
    path + "/orders?" + new URLSearchParams({ q: query }),
  );
  const detail = useResource<OrderDetail>(
    orderId ? path + "/orders/" + orderId : null,
  );
  const writable = can(store, "receiving:write");
  return (
    <div className={s.stack}>
      <PageHeading
        title="Conferência de compras"
        description="Confira pedidos de compra, NF-e, volumes e entradas de estoque da loja."
      />
      <Section
        title="Pedidos em conferência"
        action={
          writable && (
            <Button onClick={() => setCreating(!creating)}>
              {creating ? "Fechar nova conferência" : "Nova conferência"}
            </Button>
          )
        }
      >
        <form
          className={s.actions}
          onSubmit={(event) => {
            event.preventDefault();
            if (query === search.trim()) void orders.reload();
            else setQuery(search.trim());
          }}
        >
          <div className={s.grow}>
            <SearchField
              label="Buscar conferência"
              labelHidden
              placeholder="Referência do pedido"
              value={search}
              onValueChange={setSearch}
              maxLength={160}
            />
          </div>
          <Button type="submit" variant="secondary">
            Buscar
          </Button>
        </form>
        <LoadState
          loading={orders.loading}
          error={orders.error}
          retry={orders.reload}
        >
          {!!orders.data?.length && (
            <Select
              label="Conferência"
              placeholder="Selecione um pedido"
              value={
                orders.data.some((order) => order.id === orderId) ? orderId : ""
              }
              options={orders.data.map((order) => ({
                value: order.id,
                label: `${order.reference} · ${order.closed ? "Encerrada" : "Em aberto"}`,
              }))}
              onValueChange={(id) => {
                setOrderId(id);
                setCreating(false);
              }}
            />
          )}
          {orders.data?.length === 0 && !creating && (
            <NothingHere
              icon={<PackageSearch />}
              title="Nenhuma conferência encontrada"
            />
          )}
        </LoadState>
      </Section>
      {creating && writable && (
        <NewOrder
          path={path}
          onCreated={async (id) => {
            setOrderId(id);
            setCreating(false);
            if (query) setQuery("");
            else await orders.reload();
          }}
        />
      )}
      {!creating && (
        <LoadState
          loading={detail.loading && !detail.data}
          error={detail.error}
          retry={detail.reload}
        >
          {detail.data && (
            <ReceivingOrder
              key={detail.data.id}
              path={path}
              order={detail.data}
              writable={writable}
              canEditTerms={can(store, "receiving:terms")}
              refresh={detail.reload}
              refreshList={orders.reload}
            />
          )}
        </LoadState>
      )}
    </div>
  );
}

function ReceivingOrder({
  path,
  order,
  writable,
  canEditTerms,
  refresh,
  refreshList,
}: {
  path: string;
  order: OrderDetail;
  writable: boolean;
  canEditTerms: boolean;
  refresh: () => Promise<void>;
  refreshList: () => Promise<void>;
}) {
  const orderPath = path + "/orders/" + order.id;
  const sourcePath =
    path + "/sources/" + encodeURIComponent(order.connection_id);
  const [invoiceId, setInvoice] = useState("");
  const [file, setFile] = useState<File>();
  const [uploading, setUploading] = useState(false);
  const [uploadError, setUploadError] = useState("");
  const [uploadMessage, setUploadMessage] = useState("");
  const [uploadVersion, setUploadVersion] = useState(0);
  const [confirm, setConfirm] = useState(false);
  const mutation = useMutation(async () => {
    await Promise.all([refresh(), refreshList()]);
  });
  const invoice =
    order.invoices.find((entry) => entry.id === invoiceId) ?? order.invoices[0];
  const products = new Map<string, Product>();
  for (const row of order.rows) {
    if (!row.product_id.startsWith("unmapped:"))
      products.set(row.product_id, row);
  }
  async function loadXml() {
    if (!file || uploading) return;
    setUploading(true);
    setUploadError("");
    setUploadMessage("");
    try {
      const result = await upload(
        orderPath + "/invoices",
        file,
        "application/xml",
      );
      setInvoice(result.id);
      setUploadMessage(
        result.duplicate
          ? "Esta NF-e já está vinculada ao pedido. Registre cada volume separadamente."
          : "NF-e vinculada ao pedido.",
      );
      setFile(undefined);
      setUploadVersion((version) => version + 1);
      await refresh();
    } catch (error) {
      setUploadError((error as Error).message);
    } finally {
      setUploading(false);
    }
  }
  return (
    <>
      <Section
        title={`Pedido ${order.reference}`}
        description="Faturado compara as notas com o pedido. Contado inclui volumes aguardando decisão e recusados. Aceito indica o que a equipe recebeu."
        action={
          writable && (
            <Button
              variant="secondary"
              disabled={mutation.pending}
              onClick={() => {
                if (order.closed)
                  void mutation.execute(
                    orderPath + "/state",
                    { closed: false },
                    "PUT",
                  );
                else setConfirm(true);
              }}
            >
              {order.closed ? "Reabrir pedido" : "Encerrar pedido"}
            </Button>
          )
        }
      >
        <div className={s.actions}>
          <Badge>
            {order.origin === "varejonline" ? "Varejonline" : "Planilha"}
          </Badge>
          <Badge tone={order.closed ? "success" : "neutral"}>
            {order.closed ? "Encerrado" : "Em aberto"}
          </Badge>
          {order.unmapped_count > 0 && (
            <Badge tone="warning">
              {order.unmapped_count}{" "}
              {order.unmapped_count === 1
                ? "item de NF-e sem vínculo"
                : "itens de NF-e sem vínculo"}
            </Badge>
          )}
        </div>
        <SaveState
          error={confirm ? "" : mutation.error}
          saved={mutation.saved}
        />
        <SortableDataTable
          caption="Quantidades do pedido"
          rows={order.rows}
          rowKey={productKey}
          columns={[
            {
              key: "name",
              label: "Produto e unidade",
              render: (_, row) => <ProductLabel product={row} />,
            },
            {
              key: "ordered",
              label: "Pedido",
              numeric: true,
              render: (_, row) => quantity(row.ordered),
            },
            {
              key: "billed",
              label: "Faturado",
              numeric: true,
              render: (_, row) => quantity(row.billed),
            },
            {
              key: "billing_status",
              label: "Faturamento",
              render: (_, row) => (
                <ReceivingStatus value={row.billing_status} />
              ),
            },
            {
              key: "counted",
              label: "Contado",
              numeric: true,
              render: (_, row) => quantity(row.counted),
            },
            {
              key: "accepted",
              label: "Aceito",
              numeric: true,
              render: (_, row) => quantity(row.accepted),
            },
            {
              key: "pending",
              label: "Saldo a receber",
              numeric: true,
              render: (_, row) => quantity(row.pending),
            },
            {
              key: "fulfillment_status",
              label: "Entrega",
              render: (_, row) => (
                <ReceivingStatus value={row.fulfillment_status} />
              ),
            },
          ]}
        />
      </Section>
      <Section title="Notas fiscais">
        {!order.closed && writable && (
          <div className={s.fields}>
            <Input
              key={uploadVersion}
              label="XML da NF-e"
              type="file"
              accept=".xml,application/xml,text/xml"
              disabled={uploading}
              onChange={(event) => {
                setFile(event.target.files?.[0]);
                setUploadError("");
                setUploadMessage("");
              }}
            />
            <div>
              <Button
                loading={uploading}
                disabled={!file}
                onClick={() => void loadXml()}
              >
                Importar NF-e
              </Button>
            </div>
          </div>
        )}
        {uploadError && (
          <Alert tone="danger" title="Não foi possível importar a NF-e">
            {uploadError}
          </Alert>
        )}
        {uploadMessage && <p role="status">{uploadMessage}</p>}
        {invoice ? (
          <Select
            label="Nota fiscal"
            value={invoice.id}
            options={order.invoices.map((entry) => ({
              value: entry.id,
              label: `NF-e ${entry.number} · ${entry.key.slice(-8)}`,
            }))}
            onValueChange={setInvoice}
          />
        ) : (
          <NothingHere icon={<FileText />} title="Nenhuma NF-e vinculada" />
        )}
      </Section>
      {invoice && (
        <ReceivingInvoice
          key={invoice.id}
          invoice={invoice}
          path={orderPath + "/invoices/" + invoice.id}
          sourcePath={sourcePath}
          products={[...products.values()]}
          writable={writable && !order.closed}
          canEditTerms={canEditTerms}
          refresh={refresh}
        />
      )}
      <ConfirmDialog
        open={confirm}
        onOpenChange={(value) => {
          setConfirm(value);
          mutation.clear();
        }}
        title="Encerrar pedido"
        description="Use quando não houver mais remessas esperadas. O saldo a receber será registrado como falta."
        confirmLabel="Encerrar pedido"
        pending={mutation.pending}
        error={mutation.error}
        onConfirm={() =>
          mutation.execute(orderPath + "/state", { closed: true }, "PUT")
        }
      />
    </>
  );
}
