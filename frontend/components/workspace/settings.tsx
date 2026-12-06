"use client";
import { useEffect, useState } from "react";
import { Button } from "@/components/arc/button/button";
import { Input } from "@/components/arc/input/input";
import { useResource, useMutation } from "@/hooks/use-resource";
import {
  PageHeading,
  Section,
  LoadState,
  SaveState,
  ExternalAction,
} from "./ui";
import { AttendanceScheduleFields, type ExceptionDraft } from "./attendance-schedule-fields";
import { type Store, type StoreDetails, can } from "./types";
import s from "./workspace.module.css";
import { storefrontPath } from "@/lib/storefront";
const detailLabels: Record<string, string> = {
  name: "Loja",
  timezone: "Fuso horário",
  address: "Endereço",
  hours: "Funcionamento",
  trading_hours: "Horário dos indicadores",
  whatsapp: "WhatsApp",
  instagram: "Instagram",
};
function DetailsForm({
  details,
  pending,
  onSave,
}: {
  details: StoreDetails;
  pending: boolean;
  onSave: (values: Omit<StoreDetails, "name" | "timezone">) => Promise<boolean>;
}) {
  const [opening, setOpening] = useState(details.trading_hours?.[0]?.toString() ?? "");
  const [closing, setClosing] = useState(details.trading_hours?.[1]?.toString() ?? "");
  const [weekdays, setWeekdays] = useState(() => details.attendance_schedule?.weekdays ?? {});
  const [exceptions, setExceptions] = useState<ExceptionDraft[]>(() =>
    Object.entries(details.attendance_schedule?.exceptions ?? {})
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([date, hours], id) => ({ id, date, hours })),
  );
  const [scheduleError, setScheduleError] = useState("");
  const defaultHours = {
    opening: opening ? `${opening.padStart(2, "0")}:00` : "",
    closing: closing ? `${closing.padStart(2, "0")}:00` : "",
  };
  return (
    <form
      className={s.form}
      onSubmit={async (e) => {
        e.preventDefault();
        const values = new FormData(e.currentTarget);
        if (exceptions.some(({ date }) => !date)) {
          setScheduleError("Selecione uma data para cada exceção.");
          return;
        }
        const byDate = Object.fromEntries(exceptions.map(({ date, hours }) => [date, hours]));
        if (Object.keys(byDate).length !== exceptions.length) {
          setScheduleError("Use apenas uma exceção por data.");
          return;
        }
        setScheduleError("");
        await onSave({
          address: String(values.get("address")),
          hours: String(values.get("hours")),
          whatsapp: String(values.get("whatsapp")),
          instagram: String(values.get("instagram")),
          trading_hours: opening && closing ? [Number(opening), Number(closing)] : null,
          attendance_schedule: { weekdays, exceptions: byDate },
        });
      }}
    >
      <div className={s.formFields}>
        <Input
          label="Endereço"
          name="address"
          defaultValue={details.address}
          maxLength={500}
        />
        <Input
          label="Horário de funcionamento"
          name="hours"
          defaultValue={details.hours}
          maxLength={500}
        />
        <Input
          label="WhatsApp"
          name="whatsapp"
          defaultValue={details.whatsapp}
          inputMode="tel"
          pattern="[0-9]{0,15}"
          maxLength={15}
          description="Somente números, com código do país e DDD."
        />
        <Input
          label="Instagram"
          name="instagram"
          defaultValue={details.instagram}
          pattern="[a-zA-Z0-9_.]{0,50}"
          maxLength={50}
          description="Nome do perfil, sem @ ou endereço do site."
        />
      </div>
      <div className={s.formFields}>
        <Input
          label="Abertura para indicadores"
          type="number"
          min={0}
          max={closing ? Number(closing) - 1 : 23}
          value={opening}
          required={closing !== ""}
          onChange={(event) => setOpening(event.currentTarget.value)}
          description="Hora padrão no fuso da loja. Em branco, usa o horário público quando ele contém uma única faixa diária."
        />
        <Input
          label="Fechamento para indicadores"
          type="number"
          min={opening ? Number(opening) + 1 : 1}
          max={24}
          value={closing}
          required={opening !== ""}
          onChange={(event) => setClosing(event.currentTarget.value)}
          description="Use 24 para meia-noite."
        />
      </div>
      <AttendanceScheduleFields
        weekdays={weekdays}
        exceptions={exceptions}
        defaultHours={defaultHours}
        onWeekdaysChange={setWeekdays}
        onExceptionsChange={(next) => {
          setExceptions(next);
          setScheduleError("");
        }}
      />
      <SaveState error={scheduleError} saved={false} />
      <p>Fuso horário da loja: {details.timezone}</p>
      <div className={s.actionsEnd}>
        <Button type="submit" loading={pending}>
          Salvar dados da loja
        </Button>
      </div>
    </form>
  );
}
function MonthlyTarget({ store }: { store: Store }) {
  const [month, setMonth] = useState("");
  useEffect(() => {
    const parts = new Intl.DateTimeFormat("en-CA", {
      timeZone: store.timezone,
      year: "numeric",
      month: "2-digit",
    }).formatToParts(new Date());
    setMonth(
      `${parts.find((p) => p.type === "year")?.value}-${parts.find((p) => p.type === "month")?.value}`,
    );
  }, [store.timezone]);
  const r = useResource<{ month: string; amount: number }>(
      month ? `/stores/${store.id}/target?month=${month}` : null,
    ),
    mutation = useMutation(r.reload);
  return (
    <Section
      title="Meta mensal"
      description="Cada mês tem sua própria meta, sem alterar o histórico."
    >
      <Input
        label="Mês da meta"
        type="month"
        value={month}
        onChange={(e) => setMonth(e.target.value)}
        required
      />
      <SaveState {...mutation} />
      <LoadState
        error={r.error}
        loading={!r.data && r.loading}
        retry={r.reload}
      >
        {r.data && (
          <form
            key={`${r.data.month}-${r.data.amount}`}
            className={s.form}
            onSubmit={async (e) => {
              e.preventDefault();
              const values = new FormData(e.currentTarget);
              await mutation.execute(
                `/stores/${store.id}/target`,
                { month, amount: Number(values.get("amount")) },
                "PUT",
              );
            }}
          >
            <Input
              label="Meta de receita líquida (R$)"
              name="amount"
              type="number"
              min={0}
              max={10000000000}
              step="0.01"
              defaultValue={r.data.amount}
              required
            />
            <div className={s.actionsEnd}>
              <Button type="submit" loading={mutation.pending}>
                Salvar meta
              </Button>
            </div>
          </form>
        )}
      </LoadState>
    </Section>
  );
}
export function Settings({ store }: { store: Store }) {
  const r = useResource<StoreDetails>(
      can(store, "store:read") ? `/stores/${store.id}/details` : null,
    ),
    mutation = useMutation(r.reload);
  return (
    <>
      <PageHeading
        title="Configurações da loja"
        description="Dados públicos e metas de vendas."
        action={
          can(store, "catalog:read") ? (
            <ExternalAction href={storefrontPath(store.slug)}>
              Ver loja pública
            </ExternalAction>
          ) : undefined
        }
      />
      {can(store, "store:read") && (
        <Section
          title="Dados da loja"
          description="O endereço, os contatos e o horário aparecem na vitrine pública."
        >
          <SaveState {...mutation} />
          <LoadState
            error={r.error}
            loading={!r.data && r.loading}
            retry={r.reload}
          >
            {r.data &&
              (can(store, "store:write") ? (
                <DetailsForm
                  key={JSON.stringify(r.data)}
                  details={r.data}
                  pending={mutation.pending}
                  onSave={(values) =>
                    mutation.execute(
                      `/stores/${store.id}/details`,
                      values,
                      "PUT",
                    )
                  }
                />
              ) : (
                <dl className={s.keyValues}>
                  {Object.entries(r.data).filter(([key]) => key !== "attendance_schedule").map(([key, value]) => (
                    <div key={key}>
                      <dt>{detailLabels[key] || key}</dt>
                      <dd>{Array.isArray(value)
                        ? value.map((hour) => `${hour}h`).join(" – ")
                        : typeof value === "string" ? value : "—"}</dd>
                    </div>
                  ))}
                </dl>
              ))}
          </LoadState>
        </Section>
      )}
      {can(store, "targets:write") && <MonthlyTarget store={store} />}
    </>
  );
}
