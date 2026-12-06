"use client";

import { useState } from "react";
import { Button } from "@/components/arc/button/button";
import { Input } from "@/components/arc/input/input";
import { Select } from "@/components/arc/select/select";
import { Checkbox } from "@/components/arc/checkbox/checkbox";
import { Section } from "./ui";
import type {
  Configuration,
  Employee,
  Opening,
  Policy,
} from "./workforce-types";
import s from "./workspace.module.css";

const days = [
  "Segunda",
  "Terça",
  "Quarta",
  "Quinta",
  "Sexta",
  "Sábado",
  "Domingo",
];
const policyFields = [
  ["daily_minutes", "Jornada diária (min)"],
  ["weekly_minutes", "Jornada semanal (min)"],
  ["rest_minutes", "Descanso entre jornadas (min)"],
  ["overtime_minutes", "Adicional diário de referência (min)"],
  ["break_over_four", "Intervalo acima de 4h (min)"],
  ["break_over_six", "Intervalo acima de 6h (min)"],
  ["weekly_rest_minutes", "Descanso semanal (min)"],
] as const;

function opening(form: FormData): Opening {
  return {
    start: String(form.get("open")),
    end: String(form.get("close")),
    minimum: Number(form.get("minimum")),
  };
}

function OpeningFields({
  value,
  closed,
}: {
  value: Opening | null | undefined;
  closed: boolean;
}) {
  if (closed) return null;
  return (
    <>
      <Input
        label="Abertura"
        name="open"
        type="time"
        defaultValue={value?.start.slice(0, 5) ?? "09:00"}
        required
      />
      <Input
        label="Fechamento"
        name="close"
        type="time"
        defaultValue={value?.end.slice(0, 5) ?? "18:00"}
        required
      />
      <Input
        label="Equipe mínima"
        name="minimum"
        type="number"
        min={1}
        max={100}
        defaultValue={value?.minimum ?? 1}
        required
      />
    </>
  );
}

export function WorkforceSettings({
  configuration,
  pending,
  setPolicy,
  setPerson,
}: {
  configuration: Configuration;
  pending: boolean;
  setPolicy: (policy: Policy) => Promise<boolean>;
  setPerson: (person: Employee) => Promise<boolean>;
}) {
  const policy = configuration.policy;
  const [day, setDay] = useState("0");
  const [exception, setException] = useState("");
  const [closed, setClosed] = useState(false);
  const [selected, setSelected] = useState(
    configuration.people[0]?.subject ?? "",
  );
  const person = configuration.people.find((p) => p.subject === selected);
  const weeklyWindow = policy.weekly[day];
  const dateWindow = policy.exceptions[exception];
  return (
    <>
      <Section title="Horário semanal">
        <form
          className={s.form}
          key={policy.version}
          onSubmit={(e) => {
            e.preventDefault();
            void setPolicy({
              ...policy,
              weekly: {
                ...policy.weekly,
                [day]: opening(new FormData(e.currentTarget)),
              },
            });
          }}
        >
          <div className={s.formFields}>
            <Select
              label="Dia da semana"
              value={day}
              onValueChange={setDay}
              options={days.map((label, i) => ({ label, value: String(i) }))}
            />
            <OpeningFields key={day} value={weeklyWindow} closed={false} />
          </div>
          <div className={s.actions}>
            <Button type="submit" loading={pending}>
              Salvar horário
            </Button>
            {weeklyWindow && (
              <Button
                type="button"
                variant="secondary"
                disabled={pending}
                onClick={() => {
                  const weekly = { ...policy.weekly };
                  delete weekly[day];
                  void setPolicy({ ...policy, weekly });
                }}
              >
                Fechar neste dia
              </Button>
            )}
          </div>
        </form>
      </Section>
      <Section title="Horários especiais">
        <form
          className={s.form}
          key={policy.version}
          onSubmit={(e) => {
            e.preventDefault();
            void setPolicy({
              ...policy,
              exceptions: {
                ...policy.exceptions,
                [exception]: closed
                  ? null
                  : opening(new FormData(e.currentTarget)),
              },
            });
          }}
        >
          <div className={s.formFields}>
            <Input
              label="Data da exceção"
              type="date"
              value={exception}
              onChange={(e) => {
                setException(e.target.value);
                setClosed(policy.exceptions[e.target.value] === null);
              }}
              required
            />
            <Checkbox
              label="Loja fechada"
              checked={closed}
              onCheckedChange={(value) => setClosed(value === true)}
            />
            <OpeningFields key={exception} value={dateWindow} closed={closed} />
          </div>
          <div className={s.actions}>
            <Button type="submit" loading={pending}>
              Salvar exceção
            </Button>
            {dateWindow !== undefined && (
              <Button
                type="button"
                variant="secondary"
                disabled={pending}
                onClick={() => {
                  const exceptions = { ...policy.exceptions };
                  delete exceptions[exception];
                  void setPolicy({ ...policy, exceptions });
                }}
              >
                Restaurar horário semanal
              </Button>
            )}
          </div>
        </form>
        {Object.keys(policy.exceptions).length > 0 && (
          <Select
            label="Exceções cadastradas"
            value={dateWindow !== undefined ? exception : ""}
            onValueChange={(day) => {
              setException(day);
              setClosed(policy.exceptions[day] === null);
            }}
            options={Object.entries(policy.exceptions)
              .sort()
              .map(([value, window]) => ({
                value,
                label: `${value.split("-").reverse().join("/")} · ${window ? `${window.start.slice(0, 5)}–${window.end.slice(0, 5)}` : "Fechada"}`,
              }))}
          />
        )}
      </Section>
      <Section title="Referências da jornada">
        <form
          className={s.form}
          key={policy.version}
          onSubmit={(e) => {
            e.preventDefault();
            const fields = new FormData(e.currentTarget),
              next = {
                ...policy,
                reference: String(fields.get("reference") ?? ""),
              };
            for (const [key] of policyFields)
              next[key] = Number(fields.get(key));
            void setPolicy(next);
          }}
        >
          <div className={s.formFields}>
            {policyFields.map(([key, label]) => (
              <Input
                key={key}
                name={key}
                label={label}
                type="number"
                min={
                  key === "daily_minutes" || key === "weekly_minutes" ? 60 : 0
                }
                defaultValue={policy[key]}
                required
              />
            ))}
            <Input
              label="Referência do acordo ou convenção"
              name="reference"
              defaultValue={policy.reference}
              maxLength={200}
            />
          </div>
          <Button type="submit" loading={pending}>
            Salvar referências
          </Button>
        </form>
      </Section>
      <Section title="Vínculos e carga da equipe">
        <Select
          label="Colaborador"
          value={selected}
          onValueChange={setSelected}
          options={configuration.people.map((p) => ({
            value: p.subject,
            label: p.name,
          }))}
        />
        {person && (
          <EmployeeSettings
            key={`${person.subject}:${person.version}`}
            person={person}
            pending={pending}
            onSave={setPerson}
          />
        )}
      </Section>
    </>
  );
}

function EmployeeSettings({
  person,
  pending,
  onSave,
}: {
  person: Employee;
  pending: boolean;
  onSave: (person: Employee) => Promise<boolean>;
}) {
  const [periods, setPeriods] = useState(person.periods);
  const last = periods.at(-1);
  return (
    <form
      className={s.form}
      onSubmit={(e) => {
        e.preventDefault();
        const form = new FormData(e.currentTarget);
        void onSave({
          ...person,
          periods,
          weekly_minutes: form.get("weekly")
            ? Number(form.get("weekly"))
            : null,
        });
      }}
    >
      <Input
        label="Carga semanal individual (min)"
        name="weekly"
        type="number"
        min={60}
        max={10080}
        defaultValue={person.weekly_minutes ?? undefined}
      />
      {periods.map((period, index) => (
        <div className={s.formFields} key={index}>
          <Input
            label={`Admissão no vínculo ${index + 1}`}
            type="date"
            value={period.start}
            required
            onChange={(e) =>
              setPeriods(
                periods.map((p, i) =>
                  i === index ? { ...p, start: e.target.value } : p,
                ),
              )
            }
          />
          <Input
            label={`Último dia no vínculo ${index + 1}`}
            type="date"
            min={period.start}
            value={period.end ?? ""}
            onChange={(e) =>
              setPeriods(
                periods.map((p, i) =>
                  i === index ? { ...p, end: e.target.value || null } : p,
                ),
              )
            }
          />
        </div>
      ))}
      <div className={s.actions}>
        <Button
          type="button"
          variant="secondary"
          disabled={Boolean(last && !last.end) || periods.length >= 30}
          onClick={() => setPeriods([...periods, { start: "", end: null }])}
        >
          Adicionar vínculo
        </Button>
        {last && !last.start && (
          <Button
            type="button"
            variant="ghost"
            onClick={() => setPeriods(periods.slice(0, -1))}
          >
            Descartar vínculo novo
          </Button>
        )}
        <Button type="submit" loading={pending}>
          Salvar vínculo
        </Button>
      </div>
    </form>
  );
}
