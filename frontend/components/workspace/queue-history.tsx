"use client";

import { useState, type ComponentType } from "react";
import { History } from "lucide-react";
import { Button } from "@/components/arc/button/button";
import {
  Dialog,
  DialogContent,
  DialogTrigger,
} from "@/components/arc/dialog/dialog";
import { EmptyState } from "@/components/arc/empty-state/empty-state";
import { useResource } from "@/hooks/use-resource";
import { api } from "@/lib/api";
import { queueActionLabels, type QueueHistoryEvent } from "./queue-types";
import { LoadState, Section } from "./ui";
import s from "./workspace.module.css";
import styles from "./queue.module.css";

const channels = {
  floor: "Tela da loja",
  terminal: "Terminal de presença",
  admin: "Painel",
  system: "Sistema",
};

function EventDetails({ event }: { event: QueueHistoryEvent }) {
  const { affected, reason, note, outcome, reverts_action } = event.data;
  if (affected?.length)
    return <p>{affected.map((seller) => seller.name).join(", ")}</p>;
  return (
    <>
      {reverts_action && <p>{queueActionLabels[reverts_action]}</p>}
      {outcome && <p>{outcome.success ? "Com sucesso" : "Sem sucesso"}</p>}
      {reason && <p>{reason}</p>}
      {note && <p>{note}</p>}
    </>
  );
}

export function QueueHistory({
  path,
  timezone,
  request = api,
  title,
  ConfigDetails,
}: {
  path: string;
  timezone: string;
  request?: typeof api;
  title?: string;
  ConfigDetails?: ComponentType<QueueHistoryEvent>;
}) {
  const [cursor, setCursor] = useState("");
  const history = useResource<{
    events: QueueHistoryEvent[];
    next_cursor: string | null;
    day?: string;
  }>(
    path + (cursor ? "?cursor=" + encodeURIComponent(cursor) : ""),
    cursor ? 0 : 15000,
    request,
  );
  const time = new Intl.DateTimeFormat("pt-BR", {
    dateStyle: "short",
    timeStyle: "medium",
    timeZone: timezone,
  });
  const nextCursor = history.data?.next_cursor;
  const refresh = (
    <Button variant="secondary" onClick={() => void history.reload()}>
      Atualizar
    </Button>
  );
  const body = (
    <LoadState
      loading={!history.data && history.loading}
      error={history.error}
      retry={history.reload}
    >
      {history.data &&
        (history.data.events.length ? (
          <ol className={styles.history} aria-label="Ações da Lista da vez">
            {history.data.events.map((event) => {
              const { data, action } = event;
              const actor = data.actor_name || data.actor || event.subject;
              const channel = data.channel && channels[data.channel];
              const seller =
                data.name || (event.subject !== data.actor && event.subject);
              const showSeller =
                !["login", "logout", "config", "reset"].includes(action) &&
                seller;
              return (
                <li key={event.id} className={styles.historyItem}>
                  <div>
                    <strong>
                      {data.outcome?.label ??
                        queueActionLabels[action] ??
                        action}
                    </strong>
                    {showSeller && <span> · {seller}</span>}
                    {(actor || channel) && (
                      <div className={styles.muted}>
                        {[actor, channel].filter(Boolean).join(" · ")}
                      </div>
                    )}
                    {action === "config" && ConfigDetails ? (
                      <ConfigDetails {...event} />
                    ) : (
                      <EventDetails event={event} />
                    )}
                  </div>
                  <time className={styles.muted} dateTime={event.created_at}>
                    {time.format(new Date(event.created_at))}
                  </time>
                </li>
              );
            })}
          </ol>
        ) : (
          <EmptyState
            icon={<History aria-hidden="true" />}
            title={title ? "Nenhuma ação registrada" : "Nenhuma ação neste dia"}
            description="As ações da Lista da vez aparecem aqui."
          />
        ))}
      {(cursor || nextCursor) && (
        <div className={s.actionsEnd}>
          {cursor && (
            <Button variant="secondary" onClick={() => setCursor("")}>
              Mais recentes
            </Button>
          )}
          {nextCursor && (
            <Button variant="secondary" onClick={() => setCursor(nextCursor)}>
              Mais antigas
            </Button>
          )}
        </div>
      )}
    </LoadState>
  );
  return title ? (
    <Section title={title} action={refresh}>
      {body}
    </Section>
  ) : (
    <div className={s.stack}>
      <div className={styles.historyToolbar}>
        {history.data?.day && (
          <time className={styles.muted} dateTime={history.data.day}>
            Fila de {history.data.day.split("-").reverse().join("/")}
          </time>
        )}
        {refresh}
      </div>
      {body}
    </div>
  );
}

export function DailyQueueHistory({
  path,
  day,
  timezone,
  request,
}: {
  path: string;
  day: string;
  timezone: string;
  request: typeof api;
}) {
  return (
    <div className={styles.historyTrigger}>
      <Dialog>
        <DialogTrigger asChild>
          <Button variant="secondary">
            <History size={16} aria-hidden="true" /> Histórico do dia
          </Button>
        </DialogTrigger>
        <DialogContent
          data-fq-system
          title="Histórico do dia"
          aria-describedby={undefined}
        >
          <QueueHistory
            key={day}
            path={path}
            timezone={timezone}
            request={request}
          />
        </DialogContent>
      </Dialog>
    </div>
  );
}
