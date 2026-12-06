"use client";

import { Button } from "@/components/arc/button/button";
import { DatePicker } from "@/components/arc/date-picker/date-picker";
import { Input } from "@/components/arc/input/input";
import { Select } from "@/components/arc/select/select";
import { calendarDate } from "@/components/system/date-range-filter";
import { dateValue, type AttendanceSchedule, type OpeningHours } from "./types";
import s from "./workspace.module.css";

const weekdayNames = [
  "Segunda-feira", "Terça-feira", "Quarta-feira", "Quinta-feira",
  "Sexta-feira", "Sábado", "Domingo",
];

const specificHours = { value: "custom", label: "Horário próprio" };
const closed = { value: "closed", label: "Fechado" };
const weekdayChoices = [{ value: "default", label: "Horário padrão" }, specificHours, closed];
const exceptionChoices = [specificHours, closed];

export type ExceptionDraft = { id: number; date: string; hours: OpeningHours | null };

function HoursInputs({ label, hours, onChange }: {
  label: string;
  hours: OpeningHours;
  onChange: (hours: OpeningHours) => void;
}) {
  return (
    <>
      <Input
        label={`Abertura · ${label}`}
        autoComplete="off"
        placeholder="HH:MM"
        pattern="([01][0-9]|2[0-3]):[0-5][0-9]"
        maxLength={5}
        required
        value={hours.opening}
        onChange={(event) => onChange({ ...hours, opening: event.currentTarget.value })}
      />
      <Input
        label={`Fechamento · ${label}`}
        autoComplete="off"
        placeholder="HH:MM"
        pattern="(([01][0-9]|2[0-3]):[0-5][0-9]|24:00)"
        maxLength={5}
        required
        value={hours.closing}
        onChange={(event) => onChange({ ...hours, closing: event.currentTarget.value })}
      />
    </>
  );
}

export function AttendanceScheduleFields({
  weekdays, exceptions, defaultHours, onWeekdaysChange, onExceptionsChange,
}: {
  weekdays: AttendanceSchedule["weekdays"];
  exceptions: ExceptionDraft[];
  defaultHours: OpeningHours;
  onWeekdaysChange: (weekdays: AttendanceSchedule["weekdays"]) => void;
  onExceptionsChange: (exceptions: ExceptionDraft[]) => void;
}) {
  const updateException = (id: number, patch: Partial<Omit<ExceptionDraft, "id">>) =>
    onExceptionsChange(exceptions.map((exception) => exception.id === id ? { ...exception, ...patch } : exception));
  return (
    <>
      <div className={s.form}>
        <h3>Horários por dia da semana</h3>
        <p>Use HH:MM para horários próprios e 24:00 para fechar à meia-noite.</p>
        {weekdayNames.map((label, day) => {
          const hours = weekdays[day];
          return (
            <div key={label} className={s.formFields}>
              <Select label={label} options={weekdayChoices}
                value={hours === undefined ? "default" : hours === null ? "closed" : "custom"}
                onValueChange={(mode) => {
                  const next = { ...weekdays };
                  if (mode === "default") delete next[day];
                  else next[day] = mode === "closed" ? null : defaultHours;
                  onWeekdaysChange(next);
                }} />
              {hours && <HoursInputs label={label} hours={hours}
                onChange={(next) => onWeekdaysChange({ ...weekdays, [day]: next })} />}
            </div>
          );
        })}
      </div>
      <div className={s.form}>
        <h3>Exceções por data</h3>
        <p>A exceção substitui o horário do dia da semana naquela data.</p>
        {exceptions.map((exception, index) => (
          <div key={exception.id} className={s.formFields}>
            <DatePicker label={`Data da exceção ${index + 1}`} locale="pt-BR" placeholder="Selecione a data"
              format={{ day: "2-digit", month: "2-digit", year: "numeric" }}
              value={exception.date ? calendarDate(exception.date) : undefined}
              onChange={(value) => updateException(exception.id, { date: value ? dateValue(value) : "" })} />
            <Select label={`Funcionamento da exceção ${index + 1}`} options={exceptionChoices}
              value={exception.hours === null ? "closed" : "custom"}
              onValueChange={(mode) => updateException(exception.id, { hours: mode === "closed" ? null : defaultHours })} />
            {exception.hours && <HoursInputs label={`Exceção ${index + 1}`} hours={exception.hours}
              onChange={(hours) => updateException(exception.id, { hours })} />}
            <Button type="button" variant="ghost" aria-label={`Remover exceção ${index + 1}`}
              onClick={() => onExceptionsChange(exceptions.filter(({ id }) => id !== exception.id))}>
              Remover
            </Button>
          </div>
        ))}
        <div className={s.actions}>
          <Button type="button" variant="secondary" onClick={() => onExceptionsChange([
            ...exceptions,
            { id: Math.max(-1, ...exceptions.map(({ id }) => id)) + 1, date: "", hours: defaultHours },
          ])}>Adicionar exceção</Button>
        </div>
      </div>
    </>
  );
}
