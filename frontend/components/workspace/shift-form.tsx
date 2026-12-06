"use client";
import { useState } from "react";
import { instant } from "./workforce-types";
import { Button } from "@/components/arc/button/button";
import { Input } from "@/components/arc/input/input";
import { Select } from "@/components/arc/select/select";
import { Checkbox } from "@/components/arc/checkbox/checkbox";
import { Alert } from "@/components/arc/alert/alert";
import { type Shift, type Person, localDateTime } from "./types";
import s from "./workspace.module.css";
export type ShiftValues = {
  subject: string;
  start: string;
  end: string;
  break_minutes: number;
  break_start?: string | null;
  published: boolean;
};
export function ShiftForm({
  people,
  timeZone,
  shift,
  pending,
  onSave,
  draftOnly = false,
}: {
  people: Person[];
  timeZone: string;
  shift?: Shift;
  pending: boolean;
  draftOnly?: boolean;
  onSave: (values: ShiftValues) => Promise<boolean>;
}) {
  const [person, setPerson] = useState(
      shift?.subject || people[0]?.subject || "",
    ),
    [published, setPublished] = useState(shift?.published ?? false),
    [error, setError] = useState("");
  return (
    <form
      className={s.form}
      onSubmit={async (e) => {
        e.preventDefault();
        setError("");
        const form = e.currentTarget,
          values = new FormData(form);
        let start: string, end: string, breakStart: string | null;
        try {
          start = instant(values.get("start"), timeZone);
          end = instant(values.get("end"), timeZone);
          breakStart = values.get("break_start")
            ? instant(values.get("break_start"), timeZone)
            : null;
        } catch {
          setError(
            "Informe horários válidos no fuso da loja. Evite horários ambíguos em mudanças de horário de verão.",
          );
          return;
        }
        if (new Date(end) <= new Date(start)) {
          setError("O fim do turno deve ser posterior ao início.");
          return;
        }
        if (
          (await onSave({
            subject: person,
            start,
            end,
            break_minutes: Number(values.get("break")),
            break_start: breakStart,
            published: !draftOnly && published,
          })) &&
          !shift
        )
          form.reset();
      }}
    >
      {error && (
        <Alert tone="danger" title="Revise os horários">
          {error}
        </Alert>
      )}
      <div className={s.formFields}>
        <Select
          label="Colaborador"
          value={person}
          onValueChange={setPerson}
          options={people.map((p) => ({ value: p.subject, label: p.name }))}
        />
        <Input
          label="Intervalo em minutos"
          name="break"
          type="number"
          min={0}
          max={240}
          defaultValue={shift?.break_minutes ?? 60}
          required
        />
        <Input
          label="Início do intervalo (opcional)"
          name="break_start"
          type="datetime-local"
          defaultValue={
            shift?.break_start
              ? localDateTime(shift.break_start, timeZone)
              : undefined
          }
        />
        <Input
          label="Início do turno"
          name="start"
          type="datetime-local"
          defaultValue={
            shift ? localDateTime(shift.start, timeZone) : undefined
          }
          required
        />
        <Input
          label="Fim do turno"
          name="end"
          type="datetime-local"
          defaultValue={shift ? localDateTime(shift.end, timeZone) : undefined}
          required
        />
        {!draftOnly && (
          <Checkbox
            label="Publicar para a equipe"
            checked={published}
            onCheckedChange={(v) => setPublished(v === true)}
          />
        )}
      </div>
      <p>Horários no fuso da loja: {timeZone}</p>
      <div className={s.actionsEnd}>
        <Button type="submit" loading={pending}>
          Salvar turno
        </Button>
      </div>
    </form>
  );
}
