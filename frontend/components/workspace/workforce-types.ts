import { Temporal } from "@js-temporal/polyfill";
import type { Shift } from "./types";

export const typedMarkLabels = {
  start: "Entrada",
  break: "Intervalo",
  return: "Retorno",
  end: "Saída",
};
export const markLabels = { ...typedMarkLabels, punch: "Marcação" };
export type MarkAction = keyof typeof markLabels;
export type Mark = {
  id: string;
  subject: string;
  at: string;
  action: MarkAction;
  channel: string;
};
export type Station = {
  store: string;
  timezone: string;
  subject: string;
  name: string;
  server_time: string;
  last_mark: Mark | null;
};
export type Opening = { start: string; end: string; minimum: number };
export type Policy = {
  version: number;
  daily_minutes: number;
  weekly_minutes: number;
  rest_minutes: number;
  overtime_minutes: number;
  break_over_four: number;
  break_over_six: number;
  weekly_rest_minutes: number;
  reference: string;
  weekly: Record<string, Opening>;
  exceptions: Record<string, Opening | null>;
  terminal_enabled: boolean;
};
export type Employee = {
  subject: string;
  name: string;
  version: number;
  weekly_minutes: number | null;
  periods: { start: string; end: string | null }[];
};
export type Configuration = { policy: Policy; people: Employee[] };
export type Absence = {
  id: string;
  subject: string;
  start: string;
  end: string;
  category: string;
  version: number;
};
export type Coverage = {
  planned_minutes: number;
  gap_minutes: number;
  missing_staff_minutes: number;
  gaps: { start: string; end: string; staffed: number; minimum: number }[];
};
export type Planning = {
  configured: boolean;
  baseline: Coverage;
  scenario: Coverage;
  shifts: Shift[];
  warnings: {
    shift_id: string;
    subject: string;
    start: string;
    codes: string[];
  }[];
  suggestions: (Shift & { name: string })[];
  hours: { subject: string; name: string; planned_minutes: number }[];
  absences: Absence[];
};
export type Adjustment = {
  id: string;
  subject: string;
  created_at: string;
  at: string | null;
  event_id: string | null;
  operation: "add" | "replace" | "ignore" | "restore";
  reason: string;
  action: MarkAction | null;
};
export type Measurements = {
  people: {
    subject: string;
    recorded_minutes: number;
    planned_minutes: number;
    sequence_issues: number;
    open_intervals: number;
  }[];
  original_marks: Mark[];
  adjustments: Adjustment[];
};
export const warningLabels: Record<string, string> = {
  employment: "Fora do vínculo",
  inactive: "Sem acesso à loja",
  absence: "Ausência cadastrada",
  overlap: "Turnos sobrepostos",
  rest: "Descanso entre turnos",
  daily: "Acima da jornada diária de referência",
  overtime_limit: "Acima do limite adicional configurado",
  weekly: "Acima da carga semanal",
  weekly_rest: "Descanso semanal a revisar",
  break: "Intervalo a revisar",
  unplaced_break: "Intervalo sem horário definido",
};
export const absenceLabels: Record<string, string> = {
  vacation: "Férias",
  leave: "Afastamento",
  unavailable: "Indisponibilidade",
};

export function instant(value: FormDataEntryValue | null, zone: string) {
  return Temporal.PlainDateTime.from(String(value))
    .toZonedDateTime(zone, { disambiguation: "reject" })
    .toInstant()
    .toString();
}
export function minutesLabel(minutes: number) {
  return `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, "0")}min`;
}
