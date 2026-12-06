"use client";
import { useRef, useState } from "react";
import { Users } from "lucide-react";
import { Button } from "@/components/arc/button/button";
import { Input } from "@/components/arc/input/input";
import { Select } from "@/components/arc/select/select";
import { Checkbox } from "@/components/arc/checkbox/checkbox";
import { Badge } from "@/components/arc/badge/badge";
import { Alert } from "@/components/arc/alert/alert";
import { SortableDataTable } from "@/components/arc/sortable-data-table/sortable-data-table";
import { Dialog, DialogContent } from "@/components/arc/dialog/dialog";
import { useResource, useMutation } from "@/hooks/use-resource";
import {
  PageHeading,
  Section,
  LoadState,
  SaveState,
  PersonLabel,
  ConfirmDialog,
  NothingHere,
  StatusBadge,
} from "./ui";
import {
  type Store,
  type Member,
  type PermissionsCatalog,
  roleLabels,
} from "./types";
import s from "./workspace.module.css";

type ErpUser = {
  key: string;
  name: string;
  username: string | null;
  external_id: string;
};
type ErpRoster = {
  id: string;
  branch_id: string;
  enabled: boolean;
  connected: boolean;
  paused: boolean;
  can_link: boolean;
  has_error: boolean;
  status: string | null;
  last_sync: string | null;
  users: ErpUser[];
};
type MemberValues = {
  subject?: string;
  email?: string;
  username?: string;
  erp_user_key?: string;
  name: string;
  role: string;
  permissions: string[];
};
type MemberDialog = Member | "create" | "identifier" | ErpUser;

function rosterStatus(source: ErpRoster) {
  if (source.paused) return "paused";
  if (!source.connected) return "disconnected";
  if (!source.enabled) return "disabled";
  return source.has_error ? "failed" : source.status || "pending";
}

function MemberForm({
  member,
  erpUser,
  storeMembers,
  byIdentifier,
  catalog,
  self,
  pending,
  error,
  onSave,
}: {
  member?: Member;
  erpUser?: ErpUser;
  storeMembers: Member[];
  byIdentifier: boolean;
  catalog: PermissionsCatalog;
  self: boolean;
  pending: boolean;
  error: string;
  onSave: (values: MemberValues) => Promise<boolean>;
}) {
  const emailFlow = !member && !byIdentifier && !erpUser;
  const managed = Boolean(erpUser || member?.erp_managed);
  const roles = catalog.grantable_roles.filter(
    (role) => !managed || role !== "owner",
  );
  const [role, setRole] = useState(
      member?.role ||
        (roles.includes("salesperson") ? "salesperson" : roles[0] || ""),
    ),
    [extra, setExtra] = useState(member?.permissions || []);
  const [erpSubject, setErpSubject] = useState("new");
  const existingAccess =
    erpUser && storeMembers.find((person) => person.subject === erpSubject);
  const inherited = catalog.roles[role] || [];
  const accountServiceUnavailable =
    (emailFlow || (erpUser && !existingAccess)) &&
    !catalog.invitations_configured;
  return (
    <form
      className={s.form}
      onSubmit={async (e) => {
        e.preventDefault();
        const values = new FormData(e.currentTarget);
        const identity: Partial<MemberValues> = {};
        if (erpUser) {
          identity.erp_user_key = erpUser.key;
          if (existingAccess) identity.subject = existingAccess.subject;
          else identity.username = String(values.get("username"));
        } else if (emailFlow) {
          identity.email = String(values.get("email"));
          identity.username = String(values.get("username"));
        } else {
          identity.subject = String(values.get("subject"));
        }
        await onSave({
          ...identity,
          name: String(values.get("name")),
          role: existingAccess ? existingAccess.role : role,
          permissions: existingAccess
            ? existingAccess.permissions
            : extra.filter((p) => !inherited.includes(p)),
        });
      }}
    >
      {error && (
        <Alert tone="danger" title="Não foi possível salvar o acesso">
          {error}
        </Alert>
      )}
      {accountServiceUnavailable && (
        <Alert tone="warning" title="Criação de contas indisponível">
          A configuração do serviço de contas está pendente nesta instalação.
        </Alert>
      )}
      <Input
        label="Nome do colaborador"
        name="name"
        defaultValue={member?.name || erpUser?.name}
        readOnly={managed}
        required
        maxLength={100}
      />
      {erpUser && storeMembers.length > 0 && (
        <Select
          label="Conta do Franquiliza"
          value={erpSubject}
          onValueChange={setErpSubject}
          options={[
            { value: "new", label: "Criar nova conta" },
            ...storeMembers.map((person) => ({
              value: person.subject,
              label: person.name,
            })),
          ]}
        />
      )}
      {(emailFlow || (erpUser && !existingAccess)) && (
        <Input
          label="Nome de usuário"
          name="username"
          defaultValue={erpUser?.username || ""}
          autoComplete="off"
          pattern={String.raw`[a-zA-Z0-9_.\-]{3,100}`}
          minLength={3}
          maxLength={100}
          description={
            emailFlow
              ? "Usado para entrar no Franquiliza quando a conta é nova."
              : undefined
          }
          required
        />
      )}
      {emailFlow && (
        <Input
          label="E-mail"
          name="email"
          type="email"
          autoComplete="email"
          required
          maxLength={254}
        />
      )}
      {!erpUser && !emailFlow && (
        <Input
          label="Identificador de acesso"
          name="subject"
          defaultValue={member?.subject}
          readOnly={Boolean(member)}
          required
          maxLength={200}
        />
      )}
      <Select
        label="Papel na loja"
        value={existingAccess ? existingAccess.role : role}
        onValueChange={setRole}
        disabled={self || Boolean(existingAccess) || roles.length === 0}
        options={roles.map((value) => ({
          value,
          label: roleLabels[value] || value,
        }))}
      />
      {self ? (
        <p>
          Seu próprio papel de proprietário não pode ser removido por esta tela.
        </p>
      ) : emailFlow || erpUser ? null : (
        <fieldset className={s.permissionGroup}>
          <legend>Permissões de acesso</legend>
          <p>
            O papel inclui as permissões marcadas e bloqueadas. Marque outras
            para conceder acesso adicional nesta loja.
          </p>
          {Object.entries(catalog.permissions)
            .filter(([key]) => catalog.grantable_permissions.includes(key))
            .map(([key, label]) => (
              <Checkbox
                key={key}
                label={label}
                checked={inherited.includes(key) || extra.includes(key)}
                disabled={inherited.includes(key)}
                onCheckedChange={(checked) =>
                  setExtra((prev) =>
                    checked === true
                      ? [...prev, key]
                      : prev.filter((p) => p !== key),
                  )
                }
              />
            ))}
        </fieldset>
      )}
      <div className={s.actionsEnd}>
        <Button
          type="submit"
          loading={pending}
          disabled={accountServiceUnavailable || (!existingAccess && !role)}
        >
          {erpUser
            ? "Vincular acesso"
            : emailFlow
              ? "Criar acesso"
              : "Salvar acesso"}
        </Button>
      </div>
    </form>
  );
}
export function Team({
  store,
  subject,
  onAccountChange,
}: {
  store: Store;
  subject: string;
  onAccountChange: () => Promise<void>;
}) {
  const base = `/stores/${store.id}`,
    members = useResource<Member[]>(base + "/members", 5000),
    catalog = useResource<PermissionsCatalog>(base + "/permissions"),
    roster = useResource<ErpRoster[]>(base + "/members/erp-users", 5000);
  const mutation = useMutation(async () => {
    await Promise.all([members.reload(), roster.reload(), onAccountChange()]);
  });
  const sync = useMutation(roster.reload);
  const [editing, setEditing] = useState<MemberDialog | null>(null),
    [revoking, setRevoking] = useState<Member | null>(null);
  const dialogTrigger = useRef<HTMLButtonElement>(null);
  const createButton = useRef<HTMLButtonElement>(null);
  const member =
    editing && typeof editing === "object" && "subject" in editing
      ? editing
      : undefined;
  const erpUser =
    editing && typeof editing === "object" && "key" in editing
      ? editing
      : undefined;

  const permissions = catalog.data;
  const eligibleStoreMembers = permissions
    ? (members.data || []).filter(
        (person) =>
          person.store_id === store.id &&
          person.subject !== subject &&
          person.role !== "owner" &&
          !person.erp_managed &&
          permissions.grantable_roles.includes(person.role) &&
          person.permissions.every((permission) =>
            permissions.grantable_permissions.includes(permission),
          ),
      )
    : [];

  function openMemberDialog(value: MemberDialog, trigger: HTMLButtonElement) {
    dialogTrigger.current = trigger;
    mutation.clear();
    setEditing(value);
  }

  return (
    <>
      <PageHeading
        title="Equipe e acessos"
        description="Papéis e permissões dos colaboradores nesta loja."
        action={
          <Button
            ref={createButton}
            disabled={!catalog.data}
            onClick={(event) => openMemberDialog("create", event.currentTarget)}
          >
            Novo usuário
          </Button>
        }
      />
      <SaveState
        saved={mutation.saved}
        error={editing || revoking ? "" : mutation.error}
      />
      <Section
        title="Acessos da loja"
        action={
          <Button
            variant="secondary"
            disabled={!catalog.data}
            onClick={(event) =>
              openMemberDialog("identifier", event.currentTarget)
            }
          >
            Vincular por identificador
          </Button>
        }
      >
        <LoadState
          error={members.error || catalog.error}
          loading={!members.data && members.loading}
          retry={async () => {
            await Promise.all([members.reload(), catalog.reload()]);
          }}
        >
          <div className={s.table}>
            <SortableDataTable
              rowKey="id"
              rows={members.data || []}
              caption="Acessos da loja"
              emptyMessage="Nenhum colaborador vinculado"
              columns={[
                {
                  key: "name",
                  label: "Colaborador",
                  render: (_, m) => <PersonLabel name={m.name} />,
                },
                {
                  key: "role",
                  label: "Papel",
                  render: (v) => roleLabels[String(v)] || String(v),
                },
                {
                  key: "store_id",
                  label: "Abrangência",
                  render: (v) => (
                    <Badge size="lg">
                      {v ? "Esta loja" : "Todas as lojas"}
                    </Badge>
                  ),
                },
                {
                  key: "effective_permissions",
                  label: "Acesso",
                  render: (_, m) => (
                    <div className={s.actions}>
                      {m.active ? (
                        `${m.effective_permissions.length} permissões`
                      ) : (
                        <Badge tone="warning">Suspenso pelo ERP</Badge>
                      )}
                      {m.erp_managed && m.active && (
                        <Badge>Vinculado ao ERP</Badge>
                      )}
                    </div>
                  ),
                },
                {
                  key: "id",
                  label: "Ações",
                  sortable: false,
                  render: (_, m) =>
                    m.store_id ? (
                      <div className={s.actions}>
                        <Button
                          variant="secondary"
                          disabled={
                            !catalog.data?.grantable_roles.includes(m.role) ||
                            m.permissions.some(
                              (permission) =>
                                !catalog.data?.grantable_permissions.includes(
                                  permission,
                                ),
                            )
                          }
                          onClick={(event) =>
                            openMemberDialog(m, event.currentTarget)
                          }
                        >
                          Editar acesso
                        </Button>
                        {m.subject !== subject && (
                          <Button
                            variant="ghost"
                            onClick={() => {
                              mutation.clear();
                              setRevoking(m);
                            }}
                          >
                            Revogar acesso
                          </Button>
                        )}
                      </div>
                    ) : (
                      <span>Gerenciado no negócio</span>
                    ),
                },
              ]}
            />
          </div>
        </LoadState>
      </Section>
      {(roster.error || Boolean(roster.data?.length)) && (
        <Section
          title="Usuários do ERP"
          description="A sincronização atualiza os acessos vinculados conforme a situação do usuário no ERP. Confirme o e-mail ao vincular uma conta."
        >
          <LoadState
            error={roster.error}
            loading={!roster.data && roster.loading}
            retry={roster.reload}
          >
            {sync.error && (
              <Alert tone="danger" title="Não foi possível sincronizar">
                {sync.error}
              </Alert>
            )}
            {roster.data?.map((source) => (
              <div key={source.id} className={s.stack}>
                <div className={s.actions}>
                  <strong>Varejonline · filial {source.branch_id}</strong>
                  <StatusBadge status={rosterStatus(source)} />
                  {source.last_sync && (
                    <span className={s.muted}>
                      Atualizado em{" "}
                      {new Date(source.last_sync).toLocaleString("pt-BR", {
                        timeZone: store.timezone,
                      })}
                    </span>
                  )}
                  <Button
                    variant="secondary"
                    loading={sync.pending}
                    disabled={
                      !source.connected ||
                      source.paused ||
                      (["pending", "running", "partial"].includes(
                        source.status || "",
                      ) &&
                        !source.has_error)
                    }
                    onClick={() =>
                      sync.execute(
                        `${base}/members/erp-users/${source.id}/sync`,
                      )
                    }
                  >
                    {source.enabled
                      ? "Atualizar usuários"
                      : "Ativar sincronização"}
                  </Button>
                </div>
                {source.enabled &&
                  source.last_sync &&
                  (source.users.length ? (
                    <div className={s.table}>
                      <SortableDataTable
                        rowKey="key"
                        rows={source.users}
                        caption={`Usuários do ERP · filial ${source.branch_id}`}
                        columns={[
                          {
                            key: "name",
                            label: "Usuário",
                            render: (_, user) => (
                              <PersonLabel name={user.name} />
                            ),
                          },
                          { key: "external_id", label: "Código no ERP" },
                          {
                            key: "key",
                            label: "Ações",
                            sortable: false,
                            render: (_, user) => (
                              <Button
                                variant="secondary"
                                disabled={!source.can_link || !catalog.data}
                                onClick={(event) =>
                                  openMemberDialog(user, event.currentTarget)
                                }
                              >
                                Vincular acesso
                              </Button>
                            ),
                          },
                        ]}
                      />
                    </div>
                  ) : (
                    <NothingHere
                      title="Nenhum usuário disponível para vincular"
                      icon={<Users aria-hidden="true" />}
                    />
                  ))}
              </div>
            ))}
          </LoadState>
        </Section>
      )}
      <Dialog
        open={Boolean(editing)}
        onOpenChange={(open) => {
          if (!open && !mutation.pending) setEditing(null);
        }}
      >
        <DialogContent
          onCloseAutoFocus={(event) => {
            event.preventDefault();
            const trigger = dialogTrigger.current;
            (trigger?.isConnected ? trigger : createButton.current)?.focus();
          }}
          title={
            member
              ? "Editar acesso"
              : erpUser
                ? "Vincular usuário do ERP"
                : editing === "identifier"
                  ? "Vincular por identificador"
                  : "Novo usuário"
          }
          description={
            erpUser
              ? "Contas novas recebem o link de configuração no e-mail cadastrado no Varejonline."
              : editing === "create"
                ? "Contas novas recebem um convite por e-mail para acessar esta loja."
                : "Este acesso se aplica somente à loja selecionada."
          }
        >
          {catalog.data && editing && (
            <MemberForm
              key={member?.id || erpUser?.key || String(editing)}
              member={member}
              byIdentifier={editing === "identifier"}
              erpUser={erpUser}
              storeMembers={eligibleStoreMembers}
              catalog={catalog.data}
              self={member?.subject === subject}
              pending={mutation.pending}
              error={mutation.error}
              onSave={async (values) => {
                const path = values.erp_user_key
                  ? "/members/erp-users/enroll"
                  : "/members";
                if (
                  await mutation.execute(
                    base + path,
                    values,
                    values.email || values.erp_user_key ? "POST" : "PUT",
                  )
                ) {
                  setEditing(null);
                  return true;
                }
                return false;
              }}
            />
          )}
        </DialogContent>
      </Dialog>
      <ConfirmDialog
        open={Boolean(revoking)}
        onOpenChange={(open) => {
          if (!open) setRevoking(null);
        }}
        title="Revogar acesso à loja"
        description={`${revoking?.name || "O colaborador"} perderá este vínculo de acesso. Outros vínculos e o histórico de operações serão preservados.`}
        confirmLabel="Revogar acesso"
        pending={mutation.pending}
        error={mutation.error}
        onConfirm={() =>
          mutation.execute(
            base + "/members/" + revoking?.id,
            undefined,
            "DELETE",
          )
        }
      />
    </>
  );
}
