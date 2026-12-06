"use client";

import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { ListOrdered, Undo2 } from "lucide-react";
import { Alert } from "@/components/arc/alert/alert";
import { Button } from "@/components/arc/button/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
} from "@/components/arc/dialog/dialog";
import { EmptyState } from "@/components/arc/empty-state/empty-state";
import { Select } from "@/components/arc/select/select";
import { Skeleton } from "@/components/arc/skeleton/skeleton";
import { Textarea } from "@/components/arc/textarea/textarea";
import { Workspace } from "@/components/system/workspace";
import { useMutation, useResource } from "@/hooks/use-resource";
import { ApiError, authorizedApi, type deviceApi } from "@/lib/api";
import {
  beginFloorLogin,
  clearFloorToken,
  floorApiPath,
  floorLoginError,
  floorToken,
} from "@/lib/floor-auth";
import {
  queueActionLabels,
  type FloorState,
  type QueueAction,
  type QueueReason,
  type QueueSeller,
} from "./queue-types";
import { DailyQueueHistory } from "./queue-history";
import { LoadState, PersonLabel, SaveState, Section, StatusBadge } from "./ui";
import s from "./workspace.module.css";
import styles from "./queue.module.css";

function UndoDialog({
  target,
  pending,
  error,
  close,
  submit,
}: {
  target: NonNullable<FloorState["undo"]>;
  pending: boolean;
  error: string;
  close: () => void;
  submit: (reason: string) => Promise<boolean>;
}) {
  const [text, setText] = useState("");
  const reason = text.trim();
  return (
    <Dialog
      open
      onOpenChange={(open) => {
        if (!open && !pending) close();
      }}
    >
      <DialogContent
        data-fq-system
        title="Desfazer última ação"
        description={`${target.label ?? queueActionLabels[target.action]} · ${target.name}`}
      >
        <form
          className={s.form}
          onSubmit={async (e) => {
            e.preventDefault();
            if (reason && (await submit(reason))) close();
          }}
        >
          <Textarea
            label="Motivo"
            value={text}
            onChange={(e) => setText(e.target.value)}
            maxLength={500}
            required
          />
          <SaveState error={error} saved={false} />
          <div className={s.actionsEnd}>
            <DialogClose asChild>
              <Button variant="secondary" type="button" disabled={pending}>
                Cancelar
              </Button>
            </DialogClose>
            <Button loading={pending} type="submit" disabled={!reason}>
              Desfazer ação
            </Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function OutcomeButtons({
  reasons,
  blocked,
  submit,
}: {
  reasons: QueueReason[];
  blocked: boolean;
  submit: (reason: QueueReason, note: string) => Promise<boolean>;
}) {
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const field = useRef<HTMLTextAreaElement>(null);
  const flash = useRef<Animation | null>(null);
  const showsNote = reasons.some((reason) => reason.note_mode !== "disabled");

  async function record(reason: QueueReason) {
    const text = reason.note_mode === "disabled" ? "" : note.trim();
    if (reason.note_mode === "required" && !text) {
      setError(
        reason.note_label
          ? `Observação obrigatória. ${reason.note_label}`
          : `Informe uma observação para “${reason.label}”.`,
      );
      field.current?.focus();
      flash.current?.cancel();
      if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
        flash.current =
          field.current?.animate(
            [
              { boxShadow: "0 0 0 3px var(--danger)" },
              { boxShadow: "0 0 0 0 transparent" },
            ],
            { duration: 420, easing: "ease-out" },
          ) ?? null;
      }
      return;
    }
    setError("");
    if (await submit(reason, text)) setNote("");
  }

  return (
    <div className={styles.outcomes}>
      {[true, false].map((success) => {
        const group = reasons.filter((reason) => reason.success === success);
        if (!group.length) return null;
        const label = success ? "Com sucesso" : "Sem sucesso";
        return (
          <div key={label} role="group" aria-label={label}>
            <div className={styles.outcomeLabel} aria-hidden="true">
              {label}
            </div>
            <div className={styles.actions}>
              {group.map((reason, index) => (
                <Button
                  key={reason.id}
                  type="button"
                  variant={success && index === 0 ? "primary" : "secondary"}
                  disabled={blocked}
                  title={
                    reason.note_mode === "disabled"
                      ? undefined
                      : reason.note_label || undefined
                  }
                  onClick={() => void record(reason)}
                >
                  <span className={styles.reasonLabel}>{reason.label}</span>
                </Button>
              ))}
            </div>
          </div>
        );
      })}
      {showsNote && (
        <Textarea
          ref={field}
          label="Observação"
          rows={2}
          maxLength={500}
          value={note}
          error={error}
          disabled={blocked}
          onChange={(event) => {
            setNote(event.target.value);
            setError("");
          }}
        />
      )}
    </div>
  );
}

export function QueueBoard({
  path,
  request,
  queue,
  disabled = false,
  showDailyHistory = false,
  onChange,
  children,
}: {
  path: string;
  request: typeof deviceApi;
  queue: ReturnType<typeof useResource<FloorState>>;
  disabled?: boolean;
  showDailyHistory?: boolean;
  onChange?: () => void;
  children?: ReactNode;
}) {
  const mutation = useMutation(async () => {
    onChange?.();
    await queue.reload();
  }, request);
  const [selected, setSelected] = useState("");
  const [undo, setUndo] = useState<FloorState["undo"]>(null);
  const data = queue.data;
  const waiting =
    data?.people.filter((person) => person.status === "waiting") ?? [];
  const paused =
    data?.people.filter((person) => person.status === "paused") ?? [];
  const next = waiting[0];
  const canAct = (seller: QueueSeller) =>
    !data?.own_subject || seller.subject === data.own_subject;
  const out =
    data?.roster.filter(
      (seller) =>
        !data.people.some((person) => person.subject === seller.subject),
    ) ?? [];
  const selectedSeller = out.find((seller) => seller.subject === selected);
  const blocked = mutation.pending || disabled || Boolean(queue.error);
  const run = async (url: string, body: unknown) => {
    const saved = await mutation.execute(url, body);
    if (!saved) await queue.reload();
    return saved;
  };
  const command = (
    action: QueueAction,
    seller: QueueSeller,
    day: string,
    outcome?: { reason_id: string; note: string; config_version: number },
  ) =>
    run(path, {
      action,
      subject: seller.subject,
      day,
      expected_event_id: seller.last_event_id,
      ...outcome,
    });

  return (
    <>
      <LoadState
        loading={!data && queue.loading}
        error={queue.error}
        retry={queue.reload}
      >
        {data && (
          <div className={styles.floor}>
            {children}
            {showDailyHistory && (
              <DailyQueueHistory
                path={path + "/history"}
                day={data.day}
                timezone={data.timezone}
                request={request}
              />
            )}
            {next && (
              <section className={styles.next} aria-label="Próximo atendimento">
                <div>
                  <h2>Próximo atendimento</h2>
                  <div className={styles.nextPerson} aria-live="polite">
                    {next.name}
                  </div>
                </div>
                {canAct(next) && (
                  <OutcomeButtons
                    key={`${data.day}:${next.subject}:${next.last_event_id}:${data.config_version}`}
                    reasons={data.reasons}
                    blocked={blocked}
                    submit={(reason, note) =>
                      command("outcome", next, data.day, {
                        reason_id: reason.id,
                        note,
                        config_version: data.config_version,
                      })
                    }
                  />
                )}
              </section>
            )}
            {out.length > 0 && (
              <form
                className={styles.checkin}
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (
                    selectedSeller &&
                    (await command("checkin", selectedSeller, data.day))
                  )
                    setSelected("");
                }}
              >
                <Select
                  label="Vendedor para check-in"
                  placeholder="Selecione seu nome"
                  value={selectedSeller?.subject ?? ""}
                  onValueChange={setSelected}
                  options={out.map((seller) => ({
                    label: seller.name,
                    value: seller.subject,
                  }))}
                  disabled={blocked}
                />
                <Button type="submit" disabled={!selectedSeller || blocked}>
                  Fazer check-in
                </Button>
              </form>
            )}

            <SaveState
              error={undo ? "" : mutation.error}
              saved={mutation.saved}
            />
            <Section
              title="Ordem de atendimento"
              action={
                data.undo && (
                  <Button
                    variant="secondary"
                    disabled={blocked}
                    onClick={() => {
                      mutation.clear();
                      setUndo(data.undo);
                    }}
                  >
                    <Undo2 size={16} aria-hidden="true" /> Desfazer última ação
                  </Button>
                )
              }
            >
              {data.people.length ? (
                <ol className={styles.rows} aria-label="Vendedores na fila">
                  {[...waiting, ...paused].map((person, index) => (
                    <li
                      key={person.id}
                      className={styles.row}
                      aria-label={person.name}
                    >
                      <div className={styles.person}>
                        {person.status === "waiting" && (
                          <span className={styles.position}>{index + 1}.</span>
                        )}
                        <PersonLabel name={person.name} />
                        <StatusBadge status={person.status} />
                      </div>
                      {canAct(person) && (
                        <div className={styles.actions}>
                          <Button
                            variant="secondary"
                            disabled={blocked}
                            onClick={() =>
                              void command(
                                person.status === "paused" ? "resume" : "pause",
                                person,
                                data.day,
                              )
                            }
                          >
                            {person.status === "paused" ? "Retomar" : "Pausar"}
                          </Button>
                          <Button
                            variant="ghost"
                            disabled={blocked}
                            onClick={() =>
                              void command("checkout", person, data.day)
                            }
                          >
                            Fazer check-out
                          </Button>
                        </div>
                      )}
                    </li>
                  ))}
                </ol>
              ) : (
                <EmptyState
                  icon={<ListOrdered aria-hidden="true" />}
                  title="Fila vazia"
                  description={
                    data.roster.length
                      ? "Selecione seu nome para fazer check-in."
                      : "A loja ainda não tem vendedores habilitados para a fila."
                  }
                />
              )}
            </Section>
          </div>
        )}
      </LoadState>
      {undo && (
        <UndoDialog
          target={undo}
          pending={mutation.pending}
          error={mutation.error}
          close={() => setUndo(null)}
          submit={(reason) =>
            run(path + "/revert", { event_id: undo.id, reason })
          }
        />
      )}
    </>
  );
}

function SharedQueue({
  storeId,
  token,
  closeSession,
}: {
  storeId: string;
  token: string;
  closeSession: (message?: string) => void;
}) {
  const path = floorApiPath(storeId);
  const request = useCallback(
    async (url: string, init?: RequestInit) => {
      try {
        return await authorizedApi(url, token, { ...init, cache: "no-store" });
      } catch (error) {
        if (
          error instanceof ApiError &&
          (error.status === 401 || error.status === 403)
        ) {
          closeSession(error.message);
        }
        throw error;
      }
    },
    [token, closeSession],
  );

  const queue = useResource<FloorState>(path, 5000, request);
  const session = useMutation(async () => closeSession(), request);
  const data = queue.data;

  return (
    <Workspace
      title="Lista da vez"
      breadcrumbs={data ? [{ label: data.store_name }] : []}
      navigation={[]}
      context={null}
      account={null}
      active=""
      actions={
        <Button
          className={styles.signout}
          variant="ghost"
          loading={session.pending}
          onClick={() =>
            void session.execute(path + "/session", undefined, "DELETE")
          }
        >
          Encerrar sessão
        </Button>
      }
    >
      <SaveState error={session.error} saved={false} />
      <QueueBoard
        path={path}
        request={request}
        queue={queue}
        disabled={session.pending}
        showDailyHistory
      >
        {data && (
          <div className={styles.sessionInfo}>
            <strong className={styles.storeOnMobile}>{data.store_name}</strong>
            <span>Sessão aberta por {data.operator}</span>
          </div>
        )}
      </QueueBoard>
    </Workspace>
  );
}

export function FloorSession({ storeId }: { storeId: string }) {
  const [token, setToken] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const initialized = useRef(false);

  useEffect(() => {
    if (initialized.current) return;
    initialized.current = true;
    setToken(floorToken(storeId));
    setError(floorLoginError(storeId));
  }, [storeId]);

  const closeSession = useCallback(
    (message = "") => {
      clearFloorToken(storeId);
      setToken("");
      setError(message);
    },
    [storeId],
  );

  if (token)
    return (
      <SharedQueue
        storeId={storeId}
        token={token}
        closeSession={closeSession}
      />
    );
  return (
    <main className={s.login}>
      <span className={s.brand}>Franquiliza</span>
      {token === null ? (
        <Skeleton lines={3} label="Carregando sessão da loja" />
      ) : (
        <>
          <h1>Lista da vez</h1>
          <p>Entre com uma conta vinculada à loja para abrir a fila.</p>
          {error && (
            <Alert tone="danger" title="Sessão da loja">
              {error}
            </Alert>
          )}
          <Button
            loading={pending}
            onClick={async () => {
              setPending(true);
              setError("");
              try {
                const next = await beginFloorLogin(storeId);
                if (next) setToken(next);
              } catch (error) {
                setError(
                  (error as Error).message || "Não foi possível abrir a fila.",
                );
              } finally {
                setPending(false);
              }
            }}
          >
            Entrar na loja
          </Button>
        </>
      )}
    </main>
  );
}
