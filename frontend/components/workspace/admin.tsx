"use client";
import { Button } from "@/components/arc/button/button";
import { SortableDataTable } from "@/components/arc/sortable-data-table/sortable-data-table";
import { useResource, useMutation } from "@/hooks/use-resource";
import { PageHeading, Section, LoadState, SaveState, StatusBadge } from "./ui";
import { type Admin as AdminData, formatDate } from "./types";
import s from "./workspace.module.css";
import { AdminStorefrontSettings } from "./storefront-settings";
export function Admin() {
  const r = useResource<AdminData>("/admin", 30000),
    mutation = useMutation(r.reload);
  return (
    <>
      <PageHeading
        title="Administração"
        description="Vitrines, conexões e sincronização da plataforma."
      />
      <AdminStorefrontSettings />
      <SaveState {...mutation} />
      <LoadState
        error={r.error}
        loading={!r.data && r.loading}
        retry={r.reload}
      >
        {r.data && (
          <>
            <Section title="Conexões da plataforma">
              <div className={s.table}>
                <SortableDataTable
                  rowKey="id"
                  caption="Conexões da plataforma"
                  rows={r.data.connections}
                  emptyMessage="Nenhuma conexão cadastrada"
                  columns={[
                    { key: "provider", label: "ERP" },
                    {
                      key: "status",
                      label: "Status",
                      render: (_, row) => (
                        <StatusBadge
                          status={row.paused ? "paused" : row.status}
                        />
                      ),
                    },
                    {
                      key: "last_sync",
                      label: "Última sincronização",
                      render: (v) =>
                        v ? formatDate(String(v)) : "Nenhuma carga",
                    },
                    {
                      key: "id",
                      label: "Ações",
                      sortable: false,
                      render: (_, row) => (
                        <div className={s.actions}>
                          <Button
                            variant="secondary"
                            loading={mutation.pending}
                            onClick={() =>
                              mutation.execute(
                                `/admin/connections/${row.id}/${row.paused ? "resume" : "pause"}`,
                              )
                            }
                          >
                            {row.paused ? "Retomar conexão" : "Pausar conexão"}
                          </Button>
                          <Button
                            variant="ghost"
                            loading={mutation.pending}
                            onClick={() =>
                              mutation.execute(
                                `/admin/connections/${row.id}/retry`,
                              )
                            }
                          >
                            Sincronizar agora
                          </Button>
                        </div>
                      ),
                    },
                  ]}
                />
              </div>
            </Section>
            <Section title="Execuções recentes">
              <div className={s.table}>
                <SortableDataTable
                  caption="Execuções de sincronização"
                  rowKey="id"
                  rows={r.data.jobs}
                  emptyMessage="Nenhuma execução registrada"
                  columns={[
                    {
                      key: "id",
                      label: "Execução",
                      render: (v) => String(v).slice(0, 8),
                    },
                    {
                      key: "status",
                      label: "Status",
                      render: (v) => <StatusBadge status={String(v)} />,
                    },
                    { key: "attempts", label: "Tentativas", numeric: true },
                    { key: "rows", label: "Registros", numeric: true },
                    {
                      key: "error",
                      label: "Erro",
                      render: (v) => (v ? String(v) : "Sem erro"),
                    },
                  ]}
                />
              </div>
            </Section>
          </>
        )}
      </LoadState>
    </>
  );
}
