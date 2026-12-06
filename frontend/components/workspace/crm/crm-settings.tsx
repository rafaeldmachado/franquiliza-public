"use client";

import { useState } from "react";
import { Alert } from "@/components/arc/alert/alert";
import { Badge } from "@/components/arc/badge/badge";
import { Button } from "@/components/arc/button/button";
import { Checkbox } from "@/components/arc/checkbox/checkbox";
import { Input } from "@/components/arc/input/input";
import { Switch } from "@/components/arc/switch/switch";
import { DataPanel } from "@/components/system/blocks";
import { useMutation } from "@/hooks/use-resource";
import type { Configuration, Policy } from "./crm-types";
import s from "./crm.module.css";

export function CrmSettings({
  base,
  config,
  refresh,
}: {
  base: string;
  config: Configuration;
  refresh: () => Promise<void>;
}) {
  const draft = useMutation(refresh);
  return (
    <div className={s.flow}>
      <ContactPolicy base={base} rules={config.policy} refresh={refresh} />
      <DataPanel title="Assistente de escrita">
        {config.draft_available ? (
          <div className={s.flow}>
            <Switch
              label="Permitir rascunhos nesta loja"
              checked={config.draft_configured}
              disabled={draft.pending}
              onCheckedChange={(enabled) =>
                void draft.execute(
                  `${base}/drafts/settings`,
                  { enabled },
                  "PUT",
                )
              }
            />
            {draft.error && <Alert tone="danger" title={draft.error} />}
          </div>
        ) : (
          <Badge tone="neutral">Em breve</Badge>
        )}
      </DataPanel>
    </div>
  );
}

const policyFields: [
  keyof Omit<Policy, "work_days">,
  string,
  number,
  number,
][] = [
  ["start_hour", "Início do contato (hora)", 0, 23],
  ["end_hour", "Fim do contato (hora)", 1, 24],
  ["minimum_gap_days", "Intervalo mínimo (dias)", 1, 90],
  ["promotional_30_days", "Promoções por cliente em 30 dias", 0, 10],
  ["daily_cap", "Limite diário por pessoa", 0, 50],
  ["weekly_cap", "Limite semanal por pessoa", 0, 250],
  ["cold_start", "Capacidade inicial por dia", 0, 25],
];
const week = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"];

function ContactPolicy({
  base,
  rules,
  refresh,
}: {
  base: string;
  rules: Policy;
  refresh: () => Promise<void>;
}) {
  const [policy, setPolicy] = useState(rules);
  const mutation = useMutation(refresh);
  const dirty = JSON.stringify(policy) !== JSON.stringify(rules);
  return (
    <DataPanel title="Política de contato">
      <div className={s.flow}>
        <div className={s.controls}>
          {week.map((label, day) => (
            <Checkbox
              key={label}
              label={label}
              checked={policy.work_days.includes(day)}
              onCheckedChange={(checked) =>
                setPolicy({
                  ...policy,
                  work_days: checked
                    ? [...policy.work_days, day].sort()
                    : policy.work_days.filter((value) => value !== day),
                })
              }
            />
          ))}
        </div>
        <div className={s.controls}>
          {policyFields.map(([key, label, min, max]) => (
            <Input
              key={key}
              label={label}
              type="number"
              min={min}
              max={max}
              value={policy[key]}
              onChange={(event) =>
                setPolicy({ ...policy, [key]: Number(event.target.value) })
              }
            />
          ))}
        </div>
        {mutation.error && <Alert tone="danger" title={mutation.error} />}
        {mutation.saved && <span role="status">Política salva.</span>}
        <div className={s.controls}>
          <Button
            disabled={!dirty}
            loading={mutation.pending}
            onClick={() =>
              void mutation.execute(`${base}/policy`, policy, "PUT")
            }
          >
            Salvar política
          </Button>
          {dirty && (
            <Button
              variant="ghost"
              onClick={() => {
                setPolicy(rules);
                mutation.clear();
              }}
            >
              Cancelar
            </Button>
          )}
        </div>
      </div>
    </DataPanel>
  );
}
