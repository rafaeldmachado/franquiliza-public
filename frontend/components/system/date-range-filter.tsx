"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  DateRangePicker,
  type DateRange,
  type DateRangePreset,
} from "@/components/arc/date-range-picker/date-range-picker";

export interface SavedDateRange {
  start: string;
  end: string;
  preset?: string;
}
const keyOf = (date: Date) =>
  `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
export const calendarDate = (value: string) => {
  const [y, m, d] = value.split("-").map(Number);
  return new Date(y, m - 1, d);
};
const shift = (day: Date, n: number) =>
  new Date(day.getFullYear(), day.getMonth(), day.getDate() + n);

const workWeek = {
  key: "work_week",
  label: "Semana inteira",
  range: (today: Date) => {
    const start = shift(today, -((today.getDay() + 6) % 7));
    return { start, end: shift(start, 6) };
  },
};

export function dateTemplates() {
  return [
    {
      key: "next_7_days",
      label: "Próximos 7 dias",
      range: (t: Date) => ({ start: shift(t, 1), end: shift(t, 7) }),
    },
    {
      key: "this_month",
      label: "Este mês",
      range: (t: Date) => ({
        start: new Date(t.getFullYear(), t.getMonth(), 1),
        end: t,
      }),
    },
    {
      key: "last_month",
      label: "Mês passado",
      range: (t: Date) => ({
        start: new Date(t.getFullYear(), t.getMonth() - 1, 1),
        end: new Date(t.getFullYear(), t.getMonth(), 0),
      }),
    },
    {
      key: "this_week",
      label: "Esta semana",
      range: (t: Date) => ({ start: shift(t, -(t.getDay() + 6) % 7), end: t }),
    },
    {
      key: "last_week",
      label: "Semana passada",
      range: (t: Date) => ({
        start: shift(t, (-(t.getDay() + 6) % 7) - 7),
        end: shift(t, (-(t.getDay() + 6) % 7) - 1),
      }),
    },
    {
      key: "this_year",
      label: "Este ano",
      range: (t: Date) => ({ start: new Date(t.getFullYear(), 0, 1), end: t }),
    },
    {
      key: "last_3_months",
      label: "Últimos 3 meses",
      range: (t: Date) => ({
        start: new Date(t.getFullYear(), t.getMonth() - 2, 1),
        end: t,
      }),
    },
  ];
}
const templates = [...dateTemplates(), workWeek];
const resolve = (saved: SavedDateRange, clock: string): SavedDateRange => {
  const preset = templates.find((item) => item.key === saved.preset);
  if (!preset) return saved;
  const range = preset.range(calendarDate(clock));
  return {
    start: keyOf(range.start),
    end: keyOf(range.end),
    preset: preset.key,
  };
};
export const validDate = (value: unknown): value is string =>
  typeof value === "string" &&
  /^\d{4}-\d{2}-\d{2}$/.test(value) &&
  Number.isFinite(calendarDate(value).getTime()) &&
  keyOf(calendarDate(value)) === value;

export function useSavedDateRange(
  scope: string,
  clock: string,
  defaultPreset = "this_month",
  initialStart?: string,
  initialEnd?: string,
) {
  const fallback = useMemo(
    () =>
      initialStart && initialEnd
        ? { start: initialStart, end: initialEnd }
        : resolve({ start: clock, end: clock, preset: defaultPreset }, clock),
    [clock, defaultPreset, initialStart, initialEnd],
  );
  const [saved, setSaved] = useState(fallback);
  const [loaded, setLoaded] = useState<string | null>(null);
  const revision = JSON.stringify([
    scope,
    clock,
    defaultPreset,
    initialStart,
    initialEnd,
  ]);
  useEffect(() => {
    let next = fallback;
    try {
      const raw = localStorage.getItem(`fq:ui:v2:${scope}:date-range`);
      if (raw && raw.length < 256) {
        const value = JSON.parse(raw);
        if (
          value &&
          validDate(value.start) &&
          validDate(value.end) &&
          value.start <= value.end &&
          (!value.preset || templates.some((t) => t.key === value.preset))
        )
          next = resolve(value, clock);
      }
    } catch {
      /* Invalid/denied storage retains a functioning filter. */
    }
    setSaved(next);
    setLoaded(revision);
  }, [scope, clock, fallback, revision]);
  const update = useCallback(
    (next: SavedDateRange) => {
      if (
        !validDate(next.start) ||
        !validDate(next.end) ||
        next.start > next.end
      )
        return;
      setSaved(next);
      if (loaded === revision)
        try {
          localStorage.setItem(
            `fq:ui:v2:${scope}:date-range`,
            JSON.stringify(next),
          );
        } catch {
          /* Private mode/quota. */
        }
    },
    [loaded, revision, scope],
  );
  return [
    loaded === revision ? saved : fallback,
    update,
    loaded === revision,
  ] as const;
}

/** Compact toolbar caption; the picker itself retains its full localized interval. */
export function dateRangeSummary(value: SavedDateRange, clock: string) {
  const years =
    value.start.slice(0, 4) !== value.end.slice(0, 4) ||
    value.end.slice(0, 4) !== clock.slice(0, 4);
  const short = (date: string) =>
    `${date.slice(8)}/${date.slice(5, 7)}${years ? "/" + date.slice(2, 4) : ""}`;
  return value.start === value.end
    ? short(value.start)
    : `${short(value.start)}–${short(value.end)}`;
}

export function DateRangeFilter({
  value,
  onChange,
  clock,
  minDate,
  futureDays = 0,
  presetKeys,
}: {
  value: SavedDateRange;
  onChange: (value: SavedDateRange) => void;
  clock: string;
  minDate?: string;
  futureDays?: number;
  presetKeys?: readonly string[];
}) {
  const reference = useMemo(() => calendarDate(clock), [clock]);
  const presets: DateRangePreset[] = useMemo(
    () =>
      templates
        .filter((template) =>
          presetKeys
            ? presetKeys.includes(template.key)
            : template.key !== "work_week",
        )
        .filter((template) => futureDays > 0 || template.key !== "next_7_days")
        .map((template) => ({
          label: template.label,
          range: () => template.range(reference),
        })),
    [reference, futureDays, presetKeys],
  );
  const range = useMemo(
    () => ({ start: calendarDate(value.start), end: calendarDate(value.end) }),
    [value.start, value.end],
  );
  const change = (next: DateRange) => {
    const start = keyOf(next.start),
      end = keyOf(next.end);
    const preset = templates.find((t) => {
      if (presetKeys ? !presetKeys.includes(t.key) : t.key === "work_week")
        return false;
      const r = t.range(reference);
      return keyOf(r.start) === start && keyOf(r.end) === end;
    });
    onChange({ start, end, ...(preset ? { preset: preset.key } : {}) });
  };
  return (
    <DateRangePicker
      label="Período"
      locale="pt-BR"
      weekStartsOn={1}
      value={range}
      onChange={change}
      presets={presets}
      referenceDate={reference}
      minDate={minDate ? calendarDate(minDate) : undefined}
      maxDate={shift(reference, futureDays)}
      boundary={() => document.getElementById("workspace-content")}
    />
  );
}
