"use client";

import { Temporal } from "@js-temporal/polyfill";
import { useState } from "react";
import { Alert } from "@/components/arc/alert/alert";
import { Button } from "@/components/arc/button/button";
import { Switch } from "@/components/arc/switch/switch";
import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from "@/components/arc/tabs/tabs";
import { FilterBar } from "@/components/system/blocks";
import {
  DateRangeFilter,
  useSavedDateRange,
} from "@/components/system/date-range-filter";
import { useMutation, useResource } from "@/hooks/use-resource";
import { PageHeading, Section, LoadState, SaveState } from "./ui";
import { type Account, type Store, type Shift, can } from "./types";
import { ShiftList, WorkforcePlanning } from "./workforce-planning";
import { AttendanceMeasurements } from "./workforce-attendance";
import { KioskSettings } from "./kiosk-settings";
import { WorkforceSettings } from "./workforce-settings";
import type { Configuration, Employee, Policy } from "./workforce-types";
import w from "./workforce.module.css";

const workbookPresets = [
  "work_week",
  "next_7_days",
  "last_week",
  "this_month",
  "last_month",
] as const;

export function Shifts({ store, account }: { store: Store; account: Account }) {
  return <StoreShifts key={store.id} store={store} account={account} />;
}

function StoreShifts({ store, account }: { store: Store; account: Account }) {
  const editable = can(store, "shifts:write");
  const schedule = can(store, "shifts:read", true);
  const attendance = can(store, "attendance:read", true);
  const canRecord = store.modules?.includes("shifts");
  const base = `/stores/${store.id}`;
  const clock = Temporal.Now.plainDateISO(store.timezone).toString();
  const [range, setRange] = useSavedDateRange(
    `${account.subject}/${store.tenant_id}/${store.id}/workforce`,
    clock,
    "work_week",
  );
  const [rangeError, setRangeError] = useState("");
  const changeRange: typeof setRange = (next) => {
    if (
      Temporal.PlainDate.from(next.start).until(
        Temporal.PlainDate.from(next.end),
      ).days >= 31
    ) {
      setRangeError("Selecione um período de até 31 dias.");
      return;
    }
    setRangeError("");
    setRange(next);
  };
  const config = useResource<Configuration>(
    editable ? base + "/workforce/configuration" : null,
  );
  const mutation = useMutation(config.reload);
  const renderConfiguration = (
    render: (configuration: Configuration) => React.ReactNode,
  ) => (
    <LoadState
      error={config.error}
      loading={!config.data && config.loading}
      retry={config.reload}
    >
      {config.data && render(config.data)}
    </LoadState>
  );
  const savePolicy = (body: Policy) =>
    mutation.execute(base + "/workforce/configuration", body, "PUT");
  const savePerson = (p: Employee) =>
    mutation.execute(
      `${base}/workforce/people/${encodeURIComponent(p.subject)}`,
      {
        version: p.version,
        periods: p.periods,
        weekly_minutes: p.weekly_minutes,
      },
      "PUT",
    );
  return (
    <>
      <PageHeading
        title="Escalas e presença"
        description="Planejamento de turnos e apuração operacional de presença."
        action={
          canRecord && config.data?.policy.terminal_enabled !== false ? (
            <Button
              variant="secondary"
              onClick={() =>
                window.location.assign(
                  `/registro/${encodeURIComponent(store.id)}`,
                )
              }
            >
              Abrir terminal
            </Button>
          ) : undefined
        }
      />
      <Tabs
        defaultValue={
          schedule ? "schedule" : attendance ? "attendance" : "station"
        }
      >
        <TabsList aria-label="Escalas e presença">
          {schedule && <TabsTrigger value="schedule">Escala</TabsTrigger>}
          {attendance && <TabsTrigger value="attendance">Apuração</TabsTrigger>}
          {rangeError && <Alert tone="warning" title={rangeError} />}
          {editable && <TabsTrigger value="settings">Configuração</TabsTrigger>}
          {canRecord && <TabsTrigger value="kiosk">Terminal</TabsTrigger>}
          {!schedule && !attendance && (
            <TabsTrigger value="station">Presença</TabsTrigger>
          )}
        </TabsList>
        {schedule && (
          <TabsContent value="schedule" animated={false}>
            <div className={w.flow}>
              <FilterBar>
                <DateRangeFilter
                  clock={clock}
                  value={range}
                  onChange={changeRange}
                  presetKeys={workbookPresets}
                  futureDays={366}
                />
              </FilterBar>
              {editable ? (
                renderConfiguration((configuration) => (
                  <WorkforcePlanning
                    key={`${range.start}/${range.end}`}
                    store={store}
                    configuration={configuration}
                    start={range.start}
                    end={range.end}
                  />
                ))
              ) : (
                <PersonalSchedule
                  store={store}
                  account={account}
                  start={range.start}
                  end={range.end}
                />
              )}
            </div>
          </TabsContent>
        )}
        {attendance && (
          <TabsContent value="attendance" animated={false}>
            <div className={w.flow}>
              <FilterBar>
                <DateRangeFilter
                  clock={clock}
                  value={range}
                  onChange={changeRange}
                  presetKeys={workbookPresets}
                  futureDays={366}
                />
              </FilterBar>
              {rangeError && <Alert tone="warning" title={rangeError} />}
              <AttendanceMeasurements
                key={`${range.start}/${range.end}`}
                store={store}
                account={account}
                people={config.data?.people ?? []}
                start={range.start}
                end={range.end}
              />
            </div>
          </TabsContent>
        )}
        {editable && (
          <TabsContent value="settings" animated={false}>
            <div className={w.flow}>
              <SaveState {...mutation} />
              {renderConfiguration((configuration) => (
                <WorkforceSettings
                  configuration={configuration}
                  pending={mutation.pending}
                  setPolicy={savePolicy}
                  setPerson={savePerson}
                />
              ))}
            </div>
          </TabsContent>
        )}
        {canRecord && (
          <TabsContent value="kiosk" animated={false}>
            <div className={w.flow}>
              <SaveState {...mutation} />
              <KioskSettings
                store={store}
                manage={editable}
                terminalSwitch={
                  config.data && (
                    <Switch
                      label="Terminal habilitado"
                      checked={config.data.policy.terminal_enabled !== false}
                      disabled={mutation.pending}
                      onCheckedChange={(on) =>
                        config.data &&
                        void savePolicy({
                          ...config.data.policy,
                          terminal_enabled: on,
                        })
                      }
                    />
                  )
                }
              />
            </div>
          </TabsContent>
        )}
        {!schedule && !attendance && (
          <TabsContent value="station">
            <Section title="Terminal da loja">
              <p>Use seu acesso pessoal para registrar presença.</p>
            </Section>
          </TabsContent>
        )}
      </Tabs>
    </>
  );
}

function PersonalSchedule({
  store,
  account,
  start,
  end,
}: {
  store: Store;
  account: Account;
  start: string;
  end: string;
}) {
  const list = useResource<Shift[]>(
    `/stores/${store.id}/shifts?start=${start}&end=${end}`,
  );
  return (
    <Section title="Turnos publicados">
      <LoadState
        error={list.error}
        loading={list.loading && !list.data}
        retry={list.reload}
      >
        {list.data && (
          <ShiftList
            shifts={list.data}
            store={store}
            name={(subject) =>
              subject === account.subject ? account.name : "Colaborador"
            }
          />
        )}
      </LoadState>
    </Section>
  );
}
