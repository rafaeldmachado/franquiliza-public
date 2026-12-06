import { useState } from "react";
import { Button } from "@/components/arc/button/button";
import { Checkbox } from "@/components/arc/checkbox/checkbox";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogTrigger,
} from "@/components/arc/dialog/dialog";
import { SearchField } from "@/components/arc/search-field/search-field";
import { useResource } from "@/hooks/use-resource";
import { resourceName } from "./erp-resource-names";
import { LoadState, SaveState } from "./ui";
import s from "./connection-scope.module.css";

const collator = new Intl.Collator("pt-BR");
const normalize = (value: string) =>
  value.toLocaleLowerCase("pt-BR").normalize("NFD").replace(/\p{M}/gu, "");

export function ConnectionScope({
  storeId,
  configured,
  pending,
  error,
  onOpen,
  onSave,
}: {
  storeId: string;
  configured?: string[];
  pending: boolean;
  error: string;
  onOpen: () => void;
  onSave: (resources: string[]) => Promise<boolean>;
}) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<string[] | null>(null);
  const [search, setSearch] = useState("");
  const catalog = useResource<{ resources: { name: string }[] }>(
    open ? `/stores/${storeId}/erp/resources` : null,
  );
  const resources = (catalog.data?.resources ?? [])
    .map(({ name }) => ({ name, label: resourceName(name) }))
    .sort((a, b) => collator.compare(a.label, b.label));
  const current = configured ?? resources.map(({ name }) => name);
  const selected = new Set(draft ?? current);
  const changed =
    selected.size !== current.length ||
    current.some((name) => !selected.has(name));
  const query = normalize(search.trim());
  const matches = resources.filter(({ label }) =>
    normalize(label).includes(query),
  );

  function changeOpen(next: boolean) {
    if (pending) return;
    if (next) {
      onOpen();
      setDraft(null);
      setSearch("");
    }
    setOpen(next);
  }

  return (
    <Dialog open={open} onOpenChange={changeOpen}>
      <DialogTrigger asChild>
        <Button variant="secondary" disabled={pending}>
          Configurar escopo
        </Button>
      </DialogTrigger>
      <DialogContent
        title="Escopo da importação"
        description="Escolha os dados que esta conexão deve importar. Os dados já importados ficam disponíveis."
      >
        <LoadState
          loading={catalog.loading}
          error={catalog.error}
          retry={catalog.reload}
        >
          {catalog.data && (
            <div className={s.form}>
              <SearchField
                label="Buscar recurso"
                value={search}
                onValueChange={setSearch}
              />
              <p className={s.count} aria-live="polite">
                {selected.size} de {resources.length} recursos selecionados
              </p>
              {matches.length ? (
                <ul className={s.resources} aria-label="Recursos disponíveis">
                  {matches.map(({ name, label }) => (
                    <li key={name}>
                      <Checkbox
                        label={label}
                        checked={selected.has(name)}
                        disabled={pending}
                        onCheckedChange={(checked) => {
                          const next = new Set(selected);
                          if (checked) next.add(name);
                          else next.delete(name);
                          setDraft([...next]);
                        }}
                      />
                    </li>
                  ))}
                </ul>
              ) : (
                <p className={s.count}>Nenhum recurso encontrado.</p>
              )}
              {selected.size === 0 && (
                <p className={s.count} role="status">
                  Selecione pelo menos um recurso.
                </p>
              )}
              <SaveState error={error} saved={false} />
              <div className={s.actions}>
                <DialogClose asChild>
                  <Button variant="secondary" disabled={pending}>
                    Cancelar
                  </Button>
                </DialogClose>
                <Button
                  loading={pending}
                  disabled={!changed || selected.size === 0}
                  onClick={async () => {
                    if (await onSave([...selected])) setOpen(false);
                  }}
                >
                  Salvar escopo
                </Button>
              </div>
            </div>
          )}
        </LoadState>
      </DialogContent>
    </Dialog>
  );
}
