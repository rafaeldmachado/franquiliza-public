"use client";

import { useRef, useState } from "react";
import { Temporal } from "@js-temporal/polyfill";
import { Badge } from "@/components/arc/badge/badge";
import { Button } from "@/components/arc/button/button";
import { Input } from "@/components/arc/input/input";
import { useMutation, useResource } from "@/hooks/use-resource";
import { storefrontDate } from "./storefront-merchandising";
import { LoadState, SaveState, Section } from "./ui";
import s from "./workspace.module.css";
import css from "./storefront-configuration.module.css";

type Offer = {
  reference: string;
  percent: string | number;
  starts_at: string;
  expires_at: string;
  canceled?: boolean;
};
type Status = "active" | "scheduled" | "expired" | "canceled";
type History = Offer & { event_id: string; saved_at: string };
type Discounts = {
  discounts: (Offer & { status: Status })[];
  history: History[];
};
const statuses = {
  active: "Vigente",
  scheduled: "Programado",
  expired: "Expirado",
  canceled: "Encerrado",
};

function percentLabel(value: Offer["percent"]) {
  return `${new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 2 }).format(Number(value))}%`;
}

export function StorefrontDiscounts({
  endpoint,
  timezone,
}: {
  endpoint: string;
  timezone: string;
}) {
  const resource = useResource<Discounts>(endpoint);
  return (
    <LoadState
      error={resource.error}
      loading={!resource.data && resource.loading}
      retry={resource.reload}
    >
      {resource.data && (
        <DiscountForms
          data={resource.data}
          endpoint={endpoint}
          timezone={timezone}
          reload={resource.reload}
        />
      )}
    </LoadState>
  );
}

function DiscountForms({
  data,
  endpoint,
  timezone,
  reload,
}: {
  data: Discounts;
  endpoint: string;
  timezone: string;
  reload: () => Promise<void>;
}) {
  const referenceInput = useRef<HTMLInputElement>(null);
  const [reference, setReference] = useState("");
  const [percent, setPercent] = useState("");
  const [historyId, setHistoryId] = useState<string | null>(null);
  const [visible, setVisible] = useState(20);
  const mutation = useMutation(reload);

  function reuse(item: Offer, id: string | null = null) {
    mutation.clear();
    setReference(item.reference);
    setPercent(String(item.percent));
    setHistoryId(id);
    referenceInput.current?.focus();
  }

  return (
    <>
      <Section
        title="Desconto por referência"
        description="Use a referência exata do ERP. O desconto vale para todas as variantes dessa referência na vitrine e expira automaticamente."
      >
        <form
          className={s.form}
          onSubmit={async (event) => {
            event.preventDefault();
            const form = event.currentTarget;
            const values = new FormData(form);
            const start = Temporal.Now.zonedDateTimeISO(timezone);
            if (
              await mutation.execute(
                endpoint,
                {
                  reference: reference.trim(),
                  percent,
                  starts_at: start.toInstant().toString(),
                  expires_at: start
                    .add({ days: Number(values.get("days")) })
                    .toInstant()
                    .toString(),
                  reapplied_from: historyId,
                },
                "PUT",
              )
            ) {
              setReference("");
              setPercent("");
              setHistoryId(null);
              form.reset();
            }
          }}
        >
          <div className={s.formFields}>
            <Input
              ref={referenceInput}
              label="Referência do ERP"
              value={reference}
              onChange={(event) => {
                setReference(event.target.value);
                setHistoryId(null);
              }}
              maxLength={100}
              required
            />
            <Input
              label="Desconto (%)"
              type="number"
              value={percent}
              onChange={(event) => setPercent(event.target.value)}
              min="0.01"
              max={100}
              step="0.01"
              required
            />
            <Input
              label="Validade (dias)"
              name="days"
              type="number"
              min={1}
              max={3650}
              defaultValue={7}
              required
            />
          </div>
          <SaveState {...mutation} />
          <div className={s.actionsEnd}>
            <Button type="submit" loading={mutation.pending}>
              Salvar desconto
            </Button>
          </div>
        </form>
      </Section>
      <Section title="Descontos cadastrados">
        {data.discounts.length ? (
          <ul className={css.entries}>
            {data.discounts.slice(0, visible).map((offer) => (
              <li key={offer.reference}>
                <div>
                  <strong>
                    {offer.reference} · {percentLabel(offer.percent)}
                  </strong>
                  <small>
                    Até {storefrontDate(offer.expires_at, timezone)}
                  </small>
                </div>
                <div className={s.actions}>
                  <Badge
                    tone={offer.status === "active" ? "success" : "neutral"}
                  >
                    {statuses[offer.status]}
                  </Badge>
                  <Button
                    variant="ghost"
                    onClick={() => reuse(offer)}
                    disabled={mutation.pending}
                  >
                    Usar referência
                  </Button>
                  {(offer.status === "active" ||
                    offer.status === "scheduled") && (
                    <Button
                      variant="ghost"
                      disabled={mutation.pending}
                      onClick={() => {
                        const { status: _status, ...saved } = offer;
                        void mutation.execute(
                          endpoint,
                          { ...saved, canceled: true },
                          "PUT",
                        );
                      }}
                    >
                      Encerrar
                    </Button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <p className={css.muted}>Nenhum desconto cadastrado.</p>
        )}
        {data.discounts.length > visible && (
          <Button
            variant="secondary"
            onClick={() => setVisible((count) => count + 20)}
          >
            Ver mais descontos
          </Button>
        )}
      </Section>
      <Section title="Histórico de descontos">
        {data.history.length ? (
          <ul className={css.entries}>
            {data.history.map((offer) => (
              <li key={offer.event_id}>
                <div>
                  <strong>
                    {offer.reference} · {percentLabel(offer.percent)}
                  </strong>
                  <small>
                    {offer.canceled ? "Encerrado em " : "Salvo em "}
                    {storefrontDate(offer.saved_at, timezone)}
                  </small>
                </div>
                <Button
                  variant="ghost"
                  onClick={() => reuse(offer, offer.event_id)}
                  disabled={mutation.pending}
                >
                  Reaplicar
                </Button>
              </li>
            ))}
          </ul>
        ) : (
          <p className={css.muted}>Nenhum registro no histórico.</p>
        )}
      </Section>
    </>
  );
}
