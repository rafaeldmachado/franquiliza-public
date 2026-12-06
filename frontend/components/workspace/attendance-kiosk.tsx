"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/arc/button/button";
import { Input } from "@/components/arc/input/input";
import { Alert } from "@/components/arc/alert/alert";
import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@/components/arc/tabs/tabs";
import { api, ApiError, auth, deviceApi } from "@/lib/api";
import { kioskLogoutKey, kioskSessionKey } from "@/lib/kiosk-session";
import { useResource } from "@/hooks/use-resource";
import { QueueBoard } from "./queue-floor";
import type { FloorState } from "./queue-types";
import { LoadState, Section } from "./ui";
import { formatDate } from "./types";
import {
  markLabels,
  typedMarkLabels,
  type Mark,
  type MarkAction,
  type Station,
} from "./workforce-types";
import s from "./workforce.module.css";

export function AttendanceKiosk({ storeId }: { storeId: string }) {
  const [identified, setIdentified] = useState(false);
  const [mark, setMark] = useState<Mark>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submitting = useRef(false);
  const attempt = useRef<{ action: MarkAction; id: string } | null>(null);
  const base = `/stores/${encodeURIComponent(storeId)}/workforce`;
  const station = useResource<Station>(identified ? base + "/station" : null);
  const { roster, notice } = useKioskRoster(base, identified);
  const queueOn = !identified && Boolean(roster?.queue);
  useEffect(() => {
    setIdentified(sessionStorage.getItem(kioskSessionKey) === storeId);
  }, [storeId]);
  const release = useCallback(async () => {
    sessionStorage.removeItem(kioskSessionKey);
    setIdentified(false);
    setMark(undefined);
    setError("");
    attempt.current = null;
    setBusy(true);
    try {
      const user = await auth().getUser();
      if (user) {
        sessionStorage.setItem(kioskLogoutKey, storeId);
        await auth().signoutRedirect();
        return;
      }
    } catch {
      sessionStorage.removeItem(kioskLogoutKey);
      await auth().removeUser();
      setError(
        "A sessão local foi encerrada. Feche a janela se o provedor de login estiver indisponível.",
      );
    }
    setBusy(false);
  }, [storeId]);
  useEffect(() => {
    if (!identified || busy) return;
    const timeout = window.setTimeout(
      () => void release(),
      mark ? 20_000 : 90_000,
    );
    return () => window.clearTimeout(timeout);
  }, [identified, busy, mark, release]);

  async function identify() {
    setError("");
    setBusy(true);
    try {
      await auth().removeUser();
      await auth().signinRedirect({
        prompt: "login",
        state: { kioskStore: storeId },
      });
    } catch {
      setError("Não foi possível abrir a identificação. Tente novamente.");
      setBusy(false);
    }
  }

  async function register(action: MarkAction) {
    if (submitting.current) return;
    submitting.current = true;
    setBusy(true);
    setError("");
    if (attempt.current?.action !== action)
      attempt.current = { action, id: crypto.randomUUID() };
    try {
      const receipt: Mark = await api(base + "/marks", {
        method: "POST",
        headers: { "Idempotency-Key": attempt.current.id },
        body: JSON.stringify({ action, channel: "kiosk" }),
      });
      setMark(receipt);
      attempt.current = null;
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
      submitting.current = false;
    }
  }

  const presence = (
    <Section
      title={
        identified && station.data
          ? station.data.store
          : (roster?.store ?? "Terminal da loja")
      }
    >
      {error && (
        <Alert title="Registro pendente" tone="danger">
          {error}
        </Alert>
      )}
      {!identified ? (
        roster ? (
          <PairedTerminal
            base={base}
            roster={roster}
            identifying={busy}
            identify={identify}
          />
        ) : notice ? (
          <Alert tone="warning" title={notice} />
        ) : (
          <Button size="lg" loading={busy} onClick={() => void identify()}>
            Identificar-me
          </Button>
        )
      ) : (
        <>
          <LoadState
            error={station.error}
            loading={station.loading && !station.data}
            retry={station.reload}
          >
            {station.data && (
              <>
                <DigitalClock
                  serverTime={station.data.server_time}
                  zone={station.data.timezone}
                />
                <p>{station.data.name}</p>
                {!mark && station.data.last_mark && (
                  <p>
                    Última marcação ·{" "}
                    {markLabels[station.data.last_mark.action]} ·{" "}
                    {formatDate(
                      station.data.last_mark.at,
                      station.data.timezone,
                    )}
                  </p>
                )}
                {mark ? (
                  <Alert tone="success" title="Presença registrada">
                    {markLabels[mark.action]} ·{" "}
                    {formatDate(mark.at, station.data.timezone)}
                  </Alert>
                ) : (
                  <div className={s.kioskActions}>
                    {(
                      Object.keys(
                        typedMarkLabels,
                      ) as (keyof typeof typedMarkLabels)[]
                    ).map((action) => (
                      <Button
                        size="lg"
                        key={action}
                        disabled={busy}
                        variant={action === "start" ? "primary" : "secondary"}
                        onClick={() => void register(action)}
                      >
                        {markLabels[action]}
                      </Button>
                    ))}
                  </div>
                )}
              </>
            )}
          </LoadState>
          <Button
            size="lg"
            variant="ghost"
            disabled={busy}
            onClick={() => void release()}
          >
            {mark ? "Finalizar e liberar terminal" : "Sair do terminal"}
          </Button>
        </>
      )}
    </Section>
  );

  return (
    <main className={s.kiosk} data-fq-system>
      <div className={queueOn ? `${s.station} ${s.wide}` : s.station}>
        <header>
          <span>franquiliza</span>
          <h1>{queueOn ? "Terminal da loja" : "Registro de presença"}</h1>
        </header>
        {queueOn ? (
          <Tabs defaultValue="queue">
            <TabsList aria-label="Terminal da loja">
              <TabsTrigger value="queue">Lista da vez</TabsTrigger>
              <TabsTrigger value="attendance">Presença</TabsTrigger>
            </TabsList>
            <TabsContent value="queue" animated={false}>
              <TerminalQueue base={base} />
            </TabsContent>
            <TabsContent value="attendance" animated={false}>
              {presence}
            </TabsContent>
          </Tabs>
        ) : (
          presence
        )}
        <small>Registro operacional de presença</small>
      </div>
    </main>
  );
}

type Person = { subject: string; name: string; pin_ready: boolean };
type Roster = {
  store: string;
  timezone: string;
  server_time: string;
  queue: boolean;
  people: Person[];
};

function TerminalQueue({ base }: { base: string }) {
  const path = base + "/kiosk/queue";
  const queue = useResource<FloorState>(path, 5000, deviceApi);
  return (
    <QueueBoard path={path} request={deviceApi} queue={queue} showDailyHistory />
  );
}

function useKioskRoster(base: string, identified: boolean) {
  const [roster, setRoster] = useState<Roster | null>(null);
  const [notice, setNotice] = useState("");
  useEffect(() => {
    if (identified) return;
    const abort = new AbortController();
    async function load() {
      try {
        const data: Roster = await deviceApi(base + "/kiosk/roster", {
          cache: "no-store",
          signal: abort.signal,
        });
        if (!abort.signal.aborted) {
          setRoster(data);
          setNotice("");
        }
      } catch (e) {
        // The account sign-in remains available while the collector reconnects.
        if (e instanceof ApiError && (e.status === 401 || e.status === 403)) {
          setRoster(null);
          setNotice(e.status === 403 ? e.message : "");
        }
      }
    }
    void load();
    const interval = window.setInterval(load, 30_000);
    return () => {
      abort.abort();
      window.clearInterval(interval);
    };
  }, [base, identified]);
  return { roster, notice };
}

function DigitalClock({
  serverTime,
  zone,
}: {
  serverTime: string;
  zone: string;
}) {
  const [current, setCurrent] = useState(serverTime);
  const format = useMemo(
    () =>
      new Intl.DateTimeFormat("pt-BR", {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
        hourCycle: "h23",
        timeZone: zone,
      }),
    [zone],
  );
  useEffect(() => {
    const started = performance.now();
    const reference = Date.parse(serverTime);
    function tick() {
      setCurrent(
        new Date(reference + performance.now() - started).toISOString(),
      );
    }
    tick();
    const timer = window.setInterval(tick, 250);
    return () => window.clearInterval(timer);
  }, [serverTime]);
  return (
    <time className={s.clock} dateTime={current}>
      {format.format(new Date(current))}
    </time>
  );
}

function PairedTerminal({
  base,
  roster,
  identifying,
  identify,
}: {
  base: string;
  roster: Roster;
  identifying: boolean;
  identify: () => Promise<void>;
}) {
  const [selected, setSelected] = useState<Person>();
  const [mark, setMark] = useState<Mark>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const key = useRef("");
  const submitting = useRef(false);
  const reset = useCallback(() => {
    key.current = "";
    setSelected(undefined);
    setMark(undefined);
    setError("");
  }, []);
  useEffect(() => {
    if (!selected || busy) return;
    const timeout = window.setTimeout(reset, mark ? 5_000 : 90_000);
    return () => window.clearTimeout(timeout);
  }, [selected, mark, busy, reset]);

  const formatter = useMemo(
    () =>
      new Intl.DateTimeFormat("pt-BR", {
        dateStyle: "short",
        timeStyle: "medium",
        timeZone: roster.timezone,
      }),
    [roster.timezone],
  );

  return (
    <>
      <DigitalClock serverTime={roster.server_time} zone={roster.timezone} />
      {error && (
        <Alert title="Marcação pendente" tone="danger">
          {error}
        </Alert>
      )}
      {mark ? (
        <>
          <Alert tone="success" title="Presença registrada">
            {formatter.format(new Date(mark.at))}
          </Alert>
          <Button variant="ghost" onClick={reset}>
            Voltar à lista
          </Button>
        </>
      ) : selected ? (
        <form
          className={s.pinForm}
          onSubmit={async (event) => {
            event.preventDefault();
            if (submitting.current) return;
            submitting.current = true;
            setBusy(true);
            setError("");
            const form = event.currentTarget;
            const pin = new FormData(form).get("pin");
            key.current ||= crypto.randomUUID();
            try {
              const result = await fetch("/api/v1" + base + "/kiosk/punch", {
                method: "POST",
                cache: "no-store",
                headers: {
                  "Content-Type": "application/json",
                  "Idempotency-Key": key.current,
                },
                body: JSON.stringify({ subject: selected.subject, pin }),
              });
              const data = await result.json();
              if (!result.ok) {
                if (result.status < 500) form.reset();
                throw new Error(
                  typeof data.detail === "string"
                    ? data.detail
                    : "Revise o PIN e tente novamente.",
                );
              }
              form.reset();
              setMark(data);
            } catch (e) {
              setError((e as Error).message);
            } finally {
              submitting.current = false;
              setBusy(false);
            }
          }}
        >
          <p>{selected.name}</p>
          <Input
            autoFocus
            label="PIN pessoal"
            name="pin"
            type="password"
            inputMode="numeric"
            autoComplete="off"
            pattern="[0-9]{6}"
            maxLength={6}
            required
            disabled={busy || identifying}
          />
          <Button size="lg" type="submit" loading={busy} disabled={identifying}>
            Registrar ponto
          </Button>
          <Button
            variant="ghost"
            type="button"
            onClick={reset}
            disabled={busy || identifying}
          >
            Voltar à lista
          </Button>
        </form>
      ) : (
        <div
          className={s.kioskActions}
          aria-label="Equipe da loja"
          role="group"
        >
          {roster.people.map((person) => (
            <Button
              size="lg"
              variant="secondary"
              key={person.subject}
              disabled={identifying}
              onClick={() => {
                if (person.pin_ready) setSelected(person);
                else void identify();
              }}
            >
              {person.name}
            </Button>
          ))}
        </div>
      )}
      {!mark && (
        <Button
          size="lg"
          variant="ghost"
          loading={identifying}
          disabled={busy}
          onClick={() => void identify()}
        >
          Usar minha conta
        </Button>
      )}
    </>
  );
}
