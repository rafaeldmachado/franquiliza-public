"use client";

import { SortableDataTable } from "@/components/arc/sortable-data-table/sortable-data-table";
import { DataPanel, StatusValue } from "@/components/system/blocks";
import { useResource } from "@/hooks/use-resource";
import { biNumber, biValue } from "./bi-format";
import { LoadState } from "./ui";
import type { Store } from "./types";

const feedStatuses = {
  pending: "Aguardando primeira coleta",
  synced: "Atualizado",
  paused: "Coleta pausada",
  consent_required: "Autorização necessária",
  access_error: "Acesso indisponível",
  certificate_expired: "Certificado vencido",
  error: "Coleta indisponível",
};

type BankFeed = {
  id: string;
  label: string;
  status: keyof typeof feedStatuses;
  accounts: {
    id: string;
    subtype: "checking" | "savings";
    last_four: string | null;
    currency: string;
    amount: string;
    as_of: string;
    reference_date: string | null;
    stale: boolean;
  }[];
};

type BalanceRow = {
  id: string;
  label: string;
  account: string | null;
  amount: number | null;
  currency: string;
  as_of: string | null;
  reference_date: string | null;
  status: string;
};

const title = "Saldos bancários";

export function BankBalances({ store }: { store: Store }) {
  const resource = useResource<{ feeds: BankFeed[] }>(
    `/stores/${store.id}/bi/bank-balances`,
    180000,
  );
  if (!resource.error && !resource.data?.feeds.length) return null;

  const rows = (resource.data?.feeds ?? []).flatMap<BalanceRow>((feed) => {
    if (!feed.accounts.length) {
      return [{
        id: feed.id,
        label: feed.label,
        account: null,
        amount: null,
        currency: "BRL",
        as_of: null,
        reference_date: null,
        status: feedStatuses[feed.status],
      }];
    }
    return feed.accounts.map((account) => {
      const type = account.subtype === "savings" ? "Poupança" : "Conta corrente";
      return {
        id: account.id,
        label: feed.label,
        account: account.last_four ? `${type} ••${account.last_four}` : type,
        amount: biNumber(account.amount),
        currency: account.currency,
        as_of: account.as_of,
        reference_date: account.reference_date,
        status: account.stale && feed.status === "synced"
          ? "Saldo desatualizado"
          : feedStatuses[feed.status],
      };
    });
  });

  return (
    <DataPanel
      title={title}
      span="full"
      help="Saldos consultados diariamente. O Inter pode informar a data do último dia útil."
    >
      <LoadState
        error={resource.error ? "Tente consultar os saldos novamente." : undefined}
        loading={resource.loading && !resource.data}
        retry={resource.reload}
      >
        {rows.length > 0 && (
          <SortableDataTable
            caption={title}
            rows={rows}
            rowKey="id"
            columns={[
              { key: "label", label: "Banco" },
              { key: "account", label: "Conta" },
              {
                key: "amount", label: "Saldo informado", numeric: true,
                render: (value, row) => biValue(value, "money", row.currency),
              },
              {
                key: "as_of", label: "Data do saldo",
                render: (value, row) => row.reference_date
                  ? biValue(row.reference_date, "date", "BRL", store.timezone)
                  : biValue(value, "datetime", "BRL", store.timezone),
              },
              {
                key: "status", label: "Situação",
                render: (_, row) => (
                  <StatusValue tone={row.status === feedStatuses.synced ? "neutral" : "warning"}>
                    {row.status}
                  </StatusValue>
                ),
              },
            ]}
          />
        )}
      </LoadState>
    </DataPanel>
  );
}
