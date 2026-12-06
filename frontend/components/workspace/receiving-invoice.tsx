"use client";

import { useState } from "react";
import { PackageOpen } from "lucide-react";
import { Button } from "@/components/arc/button/button";
import { Input } from "@/components/arc/input/input";
import { Badge } from "@/components/arc/badge/badge";
import { SortableDataTable } from "@/components/arc/sortable-data-table/sortable-data-table";
import { useMutation } from "@/hooks/use-resource";
import { money } from "@/lib/api";
import { MappingForm, ParcelForm, TermsForm } from "./receiving-forms";
import { ProductLabel, ReceivingStatus } from "./receiving-shared";
import {
  type Invoice,
  type Parcel,
  type ParcelStatus,
  type Product,
  type Run,
  productKey,
  quantity,
  shortDate,
} from "./receiving-types";
import { ConfirmDialog, NothingHere, SaveState, Section } from "./ui";
import s from "./receiving.module.css";

const mappingIssues = {
  ambiguous: "Código ambíguo",
  unit: "Confira a unidade ou embalagem",
  unmapped: "Sem vínculo no catálogo",
};

type Editor =
  | { type: "mapping"; line: string }
  | { type: "count"; parcel?: Parcel }
  | { type: "terms" };

export function ReceivingInvoice({
  invoice,
  path,
  sourcePath,
  products,
  writable,
  canEditTerms,
  refresh,
}: {
  invoice: Invoice;
  path: string;
  sourcePath: string;
  products: Product[];
  writable: boolean;
  canEditTerms: boolean;
  refresh: () => Promise<void>;
}) {
  const mutation = useMutation(refresh);
  const [editor, setEditor] = useState<Editor>();
  const [confirm, setConfirm] = useState(false);
  const mapping =
    editor?.type === "mapping"
      ? invoice.items.find((item) => item.line === editor.line)
      : undefined;
  const closeEditor = () => {
    mutation.clear();
    setEditor(undefined);
  };
  const form = {
    path,
    sourcePath,
    products,
    run: mutation.execute,
    pending: mutation.pending,
    onClose: closeEditor,
  };
  const canRecord = writable && !invoice.closed;

  return (
    <>
      <Section
        title={`NF-e ${invoice.number}`}
        action={
          writable && (
            <Button
              variant="secondary"
              disabled={mutation.pending}
              onClick={() => {
                closeEditor();
                if (invoice.closed)
                  void mutation.execute(
                    path + "/state",
                    { closed: false },
                    "PUT",
                  );
                else setConfirm(true);
              }}
            >
              {invoice.closed ? "Reabrir NF-e" : "Concluir conferência da NF-e"}
            </Button>
          )
        }
      >
        <div className={s.toolbar}>
          <p className={s.fiscalKey}>
            {invoice.key}
            {invoice.issued ? " · " + shortDate(invoice.issued) : ""}
          </p>
          <Badge tone={invoice.closed ? "success" : "neutral"}>
            {invoice.closed ? "Conferência concluída" : "Em conferência"}
          </Badge>
        </div>
        <SaveState
          error={confirm ? "" : mutation.error}
          saved={mutation.saved}
        />

        <SortableDataTable
          caption="Itens da NF-e"
          rowKey="line"
          rows={invoice.items}
          columns={[
            {
              key: "name",
              label: "Código do fornecedor",
              render: (_, row) => (
                <span className={s.details}>
                  <span>
                    {row.code} · {row.name}
                  </span>
                  {row.barcode && <small>{row.barcode}</small>}
                </span>
              ),
            },
            {
              key: "quantity",
              label: "Quantidade e unidade",
              numeric: true,
              render: (_, row) => `${quantity(row.quantity)} ${row.unit}`,
            },
            {
              key: "mapping",
              label: "Vínculo no catálogo",
              render: (_, row) =>
                row.mapping ? (
                  <span className={s.details}>
                    <ProductLabel product={row.mapping} />
                    {row.mapping.factor !== "1" && (
                      <small>
                        1 {row.unit} equivale a {quantity(row.mapping.factor)}{" "}
                        {row.mapping.unit}
                      </small>
                    )}
                  </span>
                ) : (
                  <Badge tone="warning">
                    {mappingIssues[row.mapping_issue ?? "unmapped"]}
                  </Badge>
                ),
            },
            ...(canRecord
              ? [
                  {
                    key: "line",
                    label: "Ação",
                    render: (_: unknown, row: Invoice["items"][number]) => (
                      <Button
                        variant="ghost"
                        aria-label={`Vincular item ${row.code}`}
                        onClick={() => {
                          mutation.clear();
                          setEditor({ type: "mapping", line: row.line });
                        }}
                      >
                        {row.mapping ? "Revisar vínculo" : "Vincular produto"}
                      </Button>
                    ),
                  },
                ]
              : []),
          ]}
        />
        {mapping && <MappingForm key={mapping.line} {...form} item={mapping} />}

        <div className={s.group}>
          <div className={s.toolbar}>
            <h3>Volumes físicos</h3>
            {canRecord && (
              <Button
                onClick={() => {
                  mutation.clear();
                  setEditor({ type: "count" });
                }}
              >
                Contar volume
              </Button>
            )}
          </div>
          {editor?.type === "count" && (
            <ParcelForm
              key={editor.parcel?.id ?? "new"}
              {...form}
              parcel={editor.parcel}
            />
          )}
          {!invoice.parcels.length && !editor && (
            <NothingHere icon={<PackageOpen />} title="Nenhum volume contado" />
          )}
          {invoice.parcels.map((parcel) => (
            <ParcelRecord
              key={parcel.id}
              parcel={parcel}
              canRecord={canRecord}
              path={path}
              pending={mutation.pending}
              run={mutation.execute}
              onEdit={() => {
                mutation.clear();
                setEditor({ type: "count", parcel });
              }}
            />
          ))}
        </div>

        {invoice.rows.length > 0 && (
          <SortableDataTable
            caption="Quantidades desta NF-e"
            rows={invoice.rows}
            rowKey={productKey}
            columns={[
              {
                key: "name",
                label: "Produto e unidade",
                render: (_, row) => <ProductLabel product={row} />,
              },
              {
                key: "billed",
                label: "Faturado",
                numeric: true,
                render: (_, row) => quantity(row.billed),
              },
              {
                key: "counted",
                label: "Contado",
                numeric: true,
                render: (_, row) => quantity(row.counted),
              },
              {
                key: "count_status",
                label: "Contagem × NF-e",
                render: (_, row) => (
                  <ReceivingStatus value={row.count_status} />
                ),
              },
              {
                key: "accepted",
                label: "Aceito",
                numeric: true,
                render: (_, row) => quantity(row.accepted),
              },
              {
                key: "acceptance_status",
                label: "Aceite × NF-e",
                render: (_, row) => (
                  <ReceivingStatus value={row.acceptance_status} />
                ),
              },
            ]}
          />
        )}
      </Section>

      <Section
        title="Lançamento no estoque"
        description="A comparação usa entradas de compra do Varejonline vinculadas à chave da NF-e na filial do pedido. Atualize depois da sincronização."
        action={
          <Button variant="secondary" onClick={() => void refresh()}>
            Atualizar evidências
          </Button>
        }
      >
        <div className={s.actions}>
          <ReceivingStatus value={invoice.posting.status} />
          {invoice.posting.receipt && (
            <span>
              Entrada {invoice.posting.receipt.external_id} ·{" "}
              {shortDate(invoice.posting.receipt.date)}
            </span>
          )}
        </div>
        {invoice.posting.reason && <p>{invoice.posting.reason}</p>}
        {invoice.posting.rows.length > 0 && (
          <SortableDataTable
            caption="Aceite e entrada no estoque"
            rows={invoice.posting.rows}
            rowKey={productKey}
            columns={[
              {
                key: "name",
                label: "Produto e unidade",
                render: (_, row) => <ProductLabel product={row} />,
              },
              {
                key: "accepted",
                label: "Aceito",
                numeric: true,
                render: (_, row) => quantity(row.accepted),
              },
              {
                key: "posted",
                label: "Lançado",
                numeric: true,
                render: (_, row) => quantity(row.posted),
              },
              {
                key: "status",
                label: "Conferência",
                render: (_, row) => <ReceivingStatus value={row.status} />,
              },
            ]}
          />
        )}
      </Section>

      {invoice.payment && (
        <Section
          title="Condições de pagamento"
          action={
            canEditTerms && (
              <Button
                variant="secondary"
                onClick={() => {
                  mutation.clear();
                  setEditor({ type: "terms" });
                }}
              >
                Editar condições
              </Button>
            )
          }
        >
          <div className={s.actions}>
            <ReceivingStatus value={invoice.payment.status} />
            {invoice.total && (
              <span>Total da NF-e {money(Number(invoice.total))}</span>
            )}
            {invoice.terms?.total && (
              <span>
                Total acordado das parcelas {money(Number(invoice.terms.total))}
              </span>
            )}
          </div>
          {invoice.payment.issues.length > 0 && (
            <ul className={s.issues}>
              {invoice.payment.issues.map((issue) => (
                <li key={issue}>{issue}</li>
              ))}
            </ul>
          )}
          {!!invoice.installments?.length && (
            <SortableDataTable
              caption="Parcelas da NF-e"
              rows={invoice.installments.map((item, index) => ({
                ...item,
                position: index + 1,
              }))}
              rowKey="position"
              columns={[
                {
                  key: "number",
                  label: "Parcela",
                  render: (_, row) => row.number || row.position,
                },
                {
                  key: "due",
                  label: "Vencimento na NF-e",
                  render: (_, row) => shortDate(row.due),
                },
                {
                  key: "amount",
                  label: "Valor na NF-e",
                  numeric: true,
                  render: (_, row) =>
                    row.amount === null ? "—" : money(Number(row.amount)),
                },
              ]}
            />
          )}
          {!!invoice.terms?.installments.length && (
            <SortableDataTable
              caption="Parcelas acordadas"
              rows={invoice.terms.installments.map((item, index) => ({
                ...item,
                position: index + 1,
              }))}
              rowKey="position"
              columns={[
                { key: "position", label: "Parcela" },
                {
                  key: "due",
                  label: "Prazo acordado",
                  render: (_, row) =>
                    row.days === null
                      ? shortDate(row.due)
                      : `${row.days} dias após emissão`,
                },
                {
                  key: "amount",
                  label: "Valor acordado",
                  numeric: true,
                  render: (_, row) =>
                    row.amount === null ? "—" : money(Number(row.amount)),
                },
              ]}
            />
          )}
          {editor?.type === "terms" && (
            <>
              <SaveState error={mutation.error} saved={false} />
              <TermsForm
                invoicePath={path}
                terms={invoice.terms ?? null}
                run={mutation.execute}
                pending={mutation.pending}
                onClose={closeEditor}
              />
            </>
          )}
        </Section>
      )}

      <ConfirmDialog
        open={confirm}
        onOpenChange={(value) => {
          setConfirm(value);
          mutation.clear();
        }}
        title="Concluir conferência da NF-e"
        description="Confirme que todos os volumes recebidos foram decididos. Quantidades abaixo da NF-e serão registradas como falta."
        confirmLabel="Concluir conferência"
        pending={mutation.pending}
        error={mutation.error}
        onConfirm={() =>
          mutation.execute(path + "/state", { closed: true }, "PUT")
        }
      />
    </>
  );
}

function ParcelRecord({
  parcel,
  canRecord,
  path,
  pending,
  run,
  onEdit,
}: {
  parcel: Parcel;
  canRecord: boolean;
  path: string;
  pending: boolean;
  run: Run;
  onEdit: () => void;
}) {
  const [note, setNote] = useState(parcel.reason);
  const undecided = parcel.status === "counted" || parcel.status === "flagged";
  async function decide(status: Exclude<ParcelStatus, "counted">) {
    await run(
      path + "/parcels/" + parcel.id,
      {
        status,
        reason: status === "accepted" ? "" : note,
        version: parcel.version,
      },
      "PUT",
    );
  }
  return (
    <div className={s.group}>
      <div className={s.toolbar}>
        <h4>{parcel.label}</h4>
        <ReceivingStatus value={parcel.status} />
      </div>
      {parcel.items.map((item) => (
        <div className={s.toolbar} key={productKey(item)}>
          <ProductLabel product={item} />
          <span>{quantity(item.quantity)}</span>
        </div>
      ))}
      {parcel.reason && <p>{parcel.reason}</p>}
      {canRecord && undecided && (
        <>
          <Input
            label={`Motivo da pendência ou recusa · ${parcel.label}`}
            maxLength={500}
            value={note}
            onChange={(event) => setNote(event.target.value)}
          />
          <div className={s.actions}>
            <Button disabled={pending} onClick={() => void decide("accepted")}>
              Aceitar volume
            </Button>
            <Button
              variant="secondary"
              disabled={pending || !note.trim()}
              onClick={() => void decide("flagged")}
            >
              Sinalizar
            </Button>
            <Button
              variant="danger"
              disabled={pending || !note.trim()}
              onClick={() => void decide("rejected")}
            >
              Recusar volume
            </Button>
            <Button variant="ghost" disabled={pending} onClick={onEdit}>
              Corrigir contagem
            </Button>
          </div>
        </>
      )}
    </div>
  );
}
