"use client";

import { useRef, useState } from "react";
import { Temporal } from "@js-temporal/polyfill";
import { Badge } from "@/components/arc/badge/badge";
import { Button } from "@/components/arc/button/button";
import { Input } from "@/components/arc/input/input";
import { Select } from "@/components/arc/select/select";
import { Switch } from "@/components/arc/switch/switch";
import { Textarea } from "@/components/arc/textarea/textarea";
import { useMutation } from "@/hooks/use-resource";
import { SaveState, Section } from "./ui";
import s from "./workspace.module.css";
import css from "./storefront-configuration.module.css";

type Display = {
  display_name: string;
  show_prices: boolean;
  greeting: string;
  default_sort: string;
  default_profile_id: string | null;
};
const factors = [
  { key: "age", label: "Idade do estoque" },
  { key: "excess", label: "Excesso de estoque" },
  { key: "demand", label: "Demanda" },
  { key: "season", label: "Estação" },
  { key: "discount", label: "Desconto" },
  { key: "value", label: "Valor do produto" },
] as const;
type Factor = (typeof factors)[number]["key"];

const collectionSeasons = [
  { value: "summer", label: "Verão" },
  { value: "autumn", label: "Outono" },
  { value: "winter", label: "Inverno" },
  { value: "spring", label: "Primavera" },
  { value: "evergreen", label: "Todas as estações" },
] as const;
type Season = (typeof collectionSeasons)[number]["value"];
const seasonOptions = [
  { value: "auto", label: "Estação atual" },
  { value: "all", label: "Sem preferência" },
  ...collectionSeasons,
];

const presets = {
  balanced: { label: "Equilibrado", weights: [15, 20, 30, 15, 10, 10] },
  clearance: { label: "Girar estoque", weights: [30, 25, 15, 5, 25, 0] },
  ticket: { label: "Maior ticket", weights: [5, 10, 30, 10, 5, 40] },
};
type Preset = keyof typeof presets;

const criteria = [
  { key: "ageStartDays", label: "Idade inicial (dias)", defaultValue: 90, min: 0, max: 3650 },
  { key: "ageFullDays", label: "Idade para nota máxima (dias)", defaultValue: 365, min: 1, max: 7300 },
  { key: "targetWeeks", label: "Cobertura desejada (semanas)", defaultValue: 4, min: 0, max: 520, step: "any" },
  { key: "excessWeeks", label: "Cobertura para excesso máximo (semanas)", defaultValue: 20, min: 0.01, max: 1040, step: "any" },
  { key: "rotationPercent", label: "Rotação de produtos (%)", defaultValue: 8, min: 0, max: 20 },
  { key: "maxCategoryPer12", label: "Máximo da mesma categoria a cada 12", defaultValue: 4, min: 0, max: 12 },
  { key: "maxColorsPerParent", label: "Máximo de cores por referência a cada 12", defaultValue: 1, min: 1, max: 12 },
] as const;

type ScoreConfig =
  | {
      algorithm: "pi-merchandising-v1";
      weights: Record<Factor, number>;
      parameters: Partial<Record<(typeof criteria)[number]["key"], number>>;
      context: { season?: string; mapping?: Record<string, Season> };
    }
  | {
      algorithm: "stock-recency-v1";
      weights: { stock: number; recent: number };
      parameters: { stock_target?: number; recent_days?: number };
    };
type Profile = {
  id: string;
  name: string;
  config: ScoreConfig;
  archived: boolean;
};
type Schedule = {
  id: string;
  profile_id: string;
  profile_name: string;
  starts_at: string;
  expires_at: string;
  canceled: boolean;
};
export type Merchandising = {
  display: Display;
  profiles: Profile[];
  schedules: Schedule[];
};
type Reload = () => Promise<void>;
const none = "_none";
const newProfile = "_new";
const orderOptions = [
  { value: "stock-desc", label: "Maior estoque" },
  { value: "best-sellers", label: "Mais vendidos" },
  { value: "newest", label: "Cadastros recentes" },
  { value: "discount-desc", label: "Maior desconto" },
  { value: "price-asc", label: "Menor preço" },
  { value: "price-desc", label: "Maior preço" },
];

export function storefrontDate(value: string, timezone: string) {
  return new Intl.DateTimeFormat("pt-BR", {
    timeZone: timezone,
    dateStyle: "short",
    timeStyle: "short",
  }).format(new Date(value));
}

export function DisplaySettings({
  display,
  endpoint,
  reload,
}: {
  display: Display;
  endpoint: string;
  reload: Reload;
}) {
  const mutation = useMutation(reload);
  return (
    <Section title="Nome, preços e mensagem">
      <form
        key={JSON.stringify(display)}
        className={s.form}
        onSubmit={(event) => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          void mutation.execute(
            endpoint,
            {
              display_name: String(form.get("display_name") ?? "").trim(),
              show_prices: form.has("show_prices"),
              greeting: String(form.get("greeting") ?? "").trim(),
            },
            "PATCH",
          );
        }}
      >
        <div className={s.formFields}>
          <Input
            label="Nome público da loja"
            name="display_name"
            defaultValue={display.display_name}
            maxLength={120}
          />
          <Switch
            label="Mostrar preços na vitrine e na sacola"
            name="show_prices"
            defaultChecked={display.show_prices}
          />
          <div className={s.full}>
            <Textarea
              label="Mensagem inicial do WhatsApp"
              name="greeting"
              defaultValue={display.greeting}
              maxLength={300}
              rows={2}
              required
            />
          </div>
        </div>
        <SaveState {...mutation} />
        <div className={s.actionsEnd}>
          <Button type="submit" loading={mutation.pending}>
            Salvar publicação
          </Button>
        </div>
      </form>
    </Section>
  );
}

export function MerchandisingSettings({
  data,
  storeApi,
  timezone,
  reload,
}: {
  data: Merchandising;
  storeApi: string;
  timezone: string;
  reload: Reload;
}) {
  const policy = storeApi + "/policies";
  const [profileId, setProfileId] = useState(newProfile);
  const activeProfiles = data.profiles.filter((profile) => !profile.archived);
  const profile = data.profiles.find((item) => item.id === profileId);
  return (
    <>
      <Section title="Ordem inicial">
        <DefaultOrder
          display={data.display}
          profiles={activeProfiles}
          endpoint={storeApi + "/storefront/display"}
          reload={reload}
        />
      </Section>
      <Section
        title="Perfil de ordenação"
        description="Ajuste os pesos de idade, excesso, demanda, estação, desconto e valor. Os limites de diversidade distribuem categorias e cores ao longo da vitrine."
      >
        <Select
          label="Perfil"
          value={profile?.id ?? newProfile}
          options={[
            { value: newProfile, label: "Novo perfil" },
            ...data.profiles.map((item) => ({
              value: item.id,
              label: item.archived ? `${item.name} (arquivado)` : item.name,
            })),
          ]}
          onValueChange={setProfileId}
        />
        <ProfileForm
          key={profile?.id ?? newProfile}
          profile={profile}
          endpoint={policy + "/ranking_profile"}
          isDefault={
            data.display.default_sort === "merchandising" &&
            data.display.default_profile_id === profile?.id
          }
          reload={reload}
          onSave={setProfileId}
        />
      </Section>
      <Section
        title="Campanhas"
        description="Durante a validade, o perfil agendado assume a ordem inicial. A campanha usa os pesos salvos no momento do agendamento."
      >
        <Campaigns
          profiles={activeProfiles}
          schedules={data.schedules}
          endpoint={policy + "/ranking_schedule"}
          timezone={timezone}
          reload={reload}
        />
      </Section>
    </>
  );
}

function DefaultOrder({
  display,
  profiles,
  endpoint,
  reload,
}: {
  display: Display;
  profiles: Profile[];
  endpoint: string;
  reload: Reload;
}) {
  const allowed = display.show_prices ? orderOptions : orderOptions.slice(0, 3);
  const [pendingValue, setPendingValue] = useState<string>();
  const mutation = useMutation(reload);
  const options = [
    ...allowed,
    ...profiles.map(({ id, name }) => ({ value: `profile:${id}`, label: `Perfil · ${name}` })),
  ];
  const current = display.default_sort === "merchandising"
    ? `profile:${display.default_profile_id}`
    : display.default_sort;
  const selected = options.some(({ value }) => value === current) ? current : "stock-desc";
  return (
    <div className={s.form}>
      <Select
        label="Ordenar por"
        value={pendingValue ?? selected}
        options={options}
        disabled={mutation.pending}
        onValueChange={async (value) => {
          setPendingValue(value);
          const id = value.startsWith("profile:") ? value.slice("profile:".length) : null;
          await mutation.execute(
            endpoint,
            { default_sort: id ? "merchandising" : value, default_profile_id: id },
            "PATCH",
          );
          setPendingValue(undefined);
        }}
      />
      <SaveState {...mutation} />
    </div>
  );
}

function ProfileForm({
  profile,
  endpoint,
  isDefault,
  reload,
  onSave,
}: {
  profile?: Profile;
  endpoint: string;
  isDefault: boolean;
  reload: Reload;
  onSave: (id: string) => void;
}) {
  const newId = useRef<string | null>(null);
  const mutation = useMutation(reload);
  const config = profile?.config.algorithm === "pi-merchandising-v1" ? profile.config : undefined;
  const [preset, setPreset] = useState<Preset | "custom">(config ? "custom" : "balanced");
  const [weightSource, setWeightSource] = useState(preset);
  const [weightVersion, setWeightVersion] = useState(0);
  const [season, setSeason] = useState(config?.context.season ?? "auto");
  const [collections, setCollections] = useState(
    Object.entries(config?.context.mapping ?? {}).map(([name, season]) => ({ name, season })),
  );
  const [invalid, setInvalid] = useState("");
  return (
    <form
      className={s.form}
      onSubmit={async (event) => {
        event.preventDefault();
        const values = new FormData(event.currentTarget);
        const mappingEntries = collections.map(({ name, season }) => [name.trim(), season] as const);
        if (mappingEntries.some(([name]) => !name) || new Set(mappingEntries.map(([name]) => name)).size !== mappingEntries.length) {
          setInvalid("Informe referências de coleção diferentes e preenchidas.");
          return;
        }
        setInvalid("");
        const id = profile?.id ?? (newId.current ??= crypto.randomUUID());
        if (
          await mutation.execute(
            `${endpoint}/${encodeURIComponent(id)}`,
            {
              name: String(values.get("name") ?? "").trim(),
              archived: false,
              config: {
                algorithm: "pi-merchandising-v1",
                weights: Object.fromEntries(
                  factors.map(({ key }) => [key, Number(values.get(key))]),
                ),
                parameters: Object.fromEntries(
                  criteria.map(({ key }) => [key, Number(values.get(key))]),
                ),
                context: { season, mapping: Object.fromEntries(mappingEntries) },
              },
            },
            "PUT",
          )
        )
          onSave(id);
      }}
    >
      <Input
        label="Nome do perfil"
        name="name"
        defaultValue={profile?.name}
        maxLength={100}
        required
      />
      {profile?.config.algorithm === "stock-recency-v1" && (
        <p className={css.muted}>Salve o perfil para atualizar a configuração de estoque e cadastro para os seis critérios.</p>
      )}
      <Select
        label="Modelo de pesos"
        value={preset}
        options={[
          ...Object.entries(presets).map(([value, { label }]) => ({ value, label })),
          { value: "custom", label: "Personalizado", disabled: true },
        ]}
        onValueChange={(value) => {
          const next = value as Preset;
          setPreset(next);
          setWeightSource(next);
          setWeightVersion((version) => version + 1);
        }}
      />
      <div className={s.formFields} key={weightVersion}>
        {factors.map(({ key, label }, index) => (
          <Input
            key={key}
            label={`Peso · ${label}`}
            name={key}
            type="number"
            min={0}
            max={100}
            step="any"
            defaultValue={weightSource === "custom" ? config?.weights[key] : presets[weightSource].weights[index]}
            onChange={() => setPreset("custom")}
            required
          />
        ))}
      </div>
      <div className={s.formFields}>
        <Select label="Estação em destaque" value={season} options={seasonOptions} onValueChange={setSeason} />
        {criteria.map(({ key, label, defaultValue, ...limits }) => (
          <Input
            key={key}
            label={label}
            name={key}
            type="number"
            defaultValue={config?.parameters[key] ?? defaultValue}
            required
            {...limits}
          />
        ))}
      </div>
      {collections.map(({ name, season }, index) => (
        <div key={index} className={s.formFields}>
          <Input
            label={`Nome da coleção no ERP ${index + 1}`}
            value={name}
            maxLength={100}
            required
            onChange={(event) => {
              const value = event.currentTarget.value;
              setCollections((rows) => rows.map((row, position) => position === index ? { ...row, name: value } : row));
            }}
          />
          <Select
            label={`Estação da coleção ${index + 1}`}
            value={season}
            options={[...collectionSeasons]}
            onValueChange={(value) =>
              setCollections((rows) => rows.map((row, position) => position === index ? { ...row, season: value as Season } : row))
            }
          />
          <Button
            type="button"
            variant="ghost"
            onClick={() => setCollections((rows) => rows.filter((_, position) => position !== index))}
          >
            Remover estação da coleção
          </Button>
        </div>
      ))}
      <div className={s.actions}>
        <Button
          type="button"
          variant="secondary"
          disabled={collections.length >= 500}
          onClick={() => setCollections((rows) => [...rows, { name: "", season: "evergreen" }])}
        >
          Associar estação a uma coleção
        </Button>
      </div>
      <SaveState {...mutation} error={invalid || mutation.error} />
      <div className={s.actionsEnd}>
        {profile && !profile.archived && !isDefault && (
          <Button
            type="button"
            variant="secondary"
            disabled={mutation.pending}
            onClick={() =>
              void mutation.execute(
                `${endpoint}/${encodeURIComponent(profile.id)}`,
                {
                  name: profile.name,
                  config: profile.config,
                  archived: true,
                },
                "PUT",
              )
            }
          >
            Arquivar perfil
          </Button>
        )}
        <Button type="submit" loading={mutation.pending}>
          {profile?.archived ? "Reativar perfil" : "Salvar perfil"}
        </Button>
      </div>
    </form>
  );
}

function Campaigns({
  profiles,
  schedules,
  endpoint,
  timezone,
  reload,
}: {
  profiles: Profile[];
  schedules: Schedule[];
  endpoint: string;
  timezone: string;
  reload: Reload;
}) {
  const [profileId, setProfileId] = useState(none);
  const [invalid, setInvalid] = useState("");
  const newId = useRef<string | null>(null);
  const mutation = useMutation(reload);
  const clock = Date.now();
  return (
    <>
      {profiles.length > 0 && (
        <form
          className={s.form}
          onSubmit={async (event) => {
            event.preventDefault();
            const form = event.currentTarget;
            const values = new FormData(form);
            setInvalid("");
            let startsAt: string;
            let expiresAt: string;
            try {
              const instant = (key: string) =>
                Temporal.PlainDateTime.from(String(values.get(key)))
                  .toZonedDateTime(timezone, { disambiguation: "reject" })
                  .toInstant()
                  .toString();
              startsAt = instant("starts_at");
              expiresAt = instant("expires_at");
            } catch {
              setInvalid("Informe datas e horários válidos para a loja.");
              return;
            }
            if (Date.parse(expiresAt) <= Date.parse(startsAt)) {
              setInvalid("O término precisa ser posterior ao início.");
              return;
            }
            const id = (newId.current ??= crypto.randomUUID());
            if (
              await mutation.execute(
                `${endpoint}/${id}`,
                {
                  profile_id: profileId,
                  starts_at: startsAt,
                  expires_at: expiresAt,
                },
                "PUT",
              )
            ) {
              newId.current = null;
              form.reset();
              setProfileId(none);
            }
          }}
        >
          <Select
            label="Perfil da campanha"
            value={profileId}
            onValueChange={setProfileId}
            options={[
              { value: none, label: "Selecione um perfil" },
              ...profiles.map((p) => ({ value: p.id, label: p.name })),
            ]}
          />
          <div className={s.formFields}>
            <Input
              label="Início"
              type="datetime-local"
              name="starts_at"
              required
            />
            <Input
              label="Término"
              type="datetime-local"
              name="expires_at"
              required
            />
          </div>
          <div className={s.actionsEnd}>
            <Button
              type="submit"
              loading={mutation.pending}
              disabled={profileId === none}
            >
              Agendar campanha
            </Button>
          </div>
        </form>
      )}
      <SaveState {...mutation} error={invalid || mutation.error} />
      {schedules.length > 0 ? (
        <ul className={css.entries}>
          {schedules.map((item) => {
            const upcoming = Date.parse(item.starts_at) > clock;
            const ended = Date.parse(item.expires_at) <= clock;
            return (
              <li key={item.id}>
                <div>
                  <strong>{item.profile_name}</strong>
                  <small>
                    {storefrontDate(item.starts_at, timezone)} –{" "}
                    {storefrontDate(item.expires_at, timezone)}
                  </small>
                </div>
                <div className={s.actions}>
                  <Badge
                    tone={
                      upcoming || ended || item.canceled ? "neutral" : "success"
                    }
                  >
                    {item.canceled
                      ? "Cancelada"
                      : ended
                        ? "Encerrada"
                        : upcoming
                          ? "Agendada"
                          : "Em vigor"}
                  </Badge>
                  {!item.canceled && !ended && (
                    <Button
                      variant="ghost"
                      disabled={mutation.pending}
                      onClick={() =>
                        void mutation.execute(
                          `${endpoint}/${encodeURIComponent(item.id)}`,
                          {
                            profile_id: item.profile_id,
                            starts_at: item.starts_at,
                            expires_at: item.expires_at,
                            canceled: true,
                          },
                          "PUT",
                        )
                      }
                    >
                      Cancelar campanha
                    </Button>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      ) : (
        <p className={css.muted}>Nenhuma campanha agendada.</p>
      )}
    </>
  );
}
