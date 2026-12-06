"use client";
import { type ReactNode } from "react";
import { RefreshCw, ExternalLink } from "lucide-react";
import { Alert } from "@/components/arc/alert/alert";
import { Button } from "@/components/arc/button/button";
import { Badge } from "@/components/arc/badge/badge";
import { Avatar } from "@/components/arc/avatar/avatar";
import { Card } from "@/components/arc/card/card";
import { Skeleton } from "@/components/arc/skeleton/skeleton";
import { DatePicker } from "@/components/arc/date-picker/date-picker";
import {
  Dialog,
  DialogContent,
  DialogClose,
} from "@/components/arc/dialog/dialog";
import {
  TitleBarActions,
  useTitleBarActions,
} from "@/components/system/title-bar";
import { ContextHelp, DataPanel } from "@/components/system/blocks";
import { EmptyState } from "@/components/arc/empty-state/empty-state";
import { money } from "@/lib/api";
import { isPublicProductImage } from "@/lib/storefront";
import { dateValue, type Product } from "./types";
import s from "./workspace.module.css";

export function PageHeading({
  title,
  description,
  action,
}: {
  title: string;
  description?: string;
  action?: ReactNode;
}) {
  const titleBar = useTitleBarActions();
  if (titleBar !== undefined)
    return (
      <TitleBarActions>
        {description && (
          <ContextHelp label={title} summary={description}>
            {description}
          </ContextHelp>
        )}
        {action}
      </TitleBarActions>
    );
  return (
    <div className={s.pageHeading}>
      <div>
        <h1>{title}</h1>
        {description && <p>{description}</p>}
      </div>
      {action}
    </div>
  );
}
export function Section({
  title,
  description,
  action,
  children,
}: {
  title: string;
  description?: string;
  action?: ReactNode;
  children: ReactNode;
}) {
  const titleBar = useTitleBarActions();
  if (titleBar !== undefined)
    return (
      <DataPanel span="full" title={title} help={description} action={action}>
        <div className={s.stack}>{children}</div>
      </DataPanel>
    );
  return (
    <section className={s.section}>
      <div className={s.sectionHeading}>
        <div>
          <h2>{title}</h2>
          {description && <p>{description}</p>}
        </div>
        {action}
      </div>
      {children}
    </section>
  );
}
export function LoadState({
  error,
  loading,
  retry,
  children,
}: {
  error?: string;
  loading: boolean;
  retry: () => Promise<void>;
  children: ReactNode;
}) {
  return (
    <>
      {error && (
        <Alert tone="danger" title="Não foi possível carregar os dados">
          <div className={s.inline}>
            {error}
            <Button variant="secondary" onClick={retry}>
              Tentar novamente
            </Button>
          </div>
        </Alert>
      )}
      {loading ? (
        <div className={s.loading} aria-busy="true">
          <Skeleton lines={4} label="Carregando dados" />
        </div>
      ) : (
        children
      )}
    </>
  );
}
export function SaveState({ error, saved }: { error: string; saved: boolean }) {
  return (
    <>
      {error && (
        <Alert tone="danger" title="Não foi possível salvar">
          {error}
        </Alert>
      )}
      {saved && <Alert tone="success" title="Alterações salvas" />}
    </>
  );
}
const statusLabels: Record<string, string> = {
  connected: "Conectado",
  disconnected: "Não conectado",
  awaiting_authorization: "Aguardando autorização",
  branch_selection_required: "Selecione a loja",
  active: "Ativo",
  disabled: "Desativado",
  disabling: "Desativando",
  reconnect_required: "Reconexão necessária",
  pending: "Na fila",
  running: "Em execução",
  completed: "Concluído",
  completed_without_xml: "Concluído sem XML",
  partial: "Em andamento",
  completed_with_errors: "Concluído com pendências",
  failed: "Falhou",
  paused: "Pausado",
  waiting: "Disponível",
  out: "Fora da fila",
};
export function StatusBadge({ status }: { status: string }) {
  const tone =
    status === "connected" || status === "completed" || status === "active"
      ? "success"
      : status === "failed" || status === "reconnect_required"
        ? "danger"
        : status === "paused" ||
            status === "pending" ||
            status === "disconnected" ||
            status === "awaiting_authorization" ||
            status === "branch_selection_required" ||
            status === "completed_with_errors"
          ? "warning"
          : status === "running" || status === "partial"
            ? "info"
            : "neutral";
  return (
    <Badge tone={tone} size="lg" dot>
      {statusLabels[status] || status}
    </Badge>
  );
}
export function PersonLabel({ name }: { name: string }) {
  return (
    <span className={s.person}>
      <Avatar name={name} size="sm" />
      <span>{name}</span>
    </span>
  );
}
export function NothingHere({
  title,
  description = "",
  action,
  icon,
}: {
  title: string;
  description?: string;
  action?: ReactNode;
  icon?: ReactNode;
}) {
  return (
    <EmptyState
      title={title}
      description={description}
      action={action}
      icon={icon}
    />
  );
}
export function DateRange({
  start,
  end,
  onStart,
  onEnd,
  onRefresh,
  loading,
}: {
  start: string;
  end: string;
  onStart: (d: string) => void;
  onEnd: (d: string) => void;
  onRefresh: () => Promise<void>;
  loading: boolean;
}) {
  const parse = (v: string) => (v ? new Date(v + "T12:00:00") : undefined);
  return (
    <div className={s.dateRange}>
      <DatePicker
        label="De"
        locale="pt-BR"
        format={{ day: "2-digit", month: "2-digit", year: "numeric" }}
        value={parse(start)}
        onChange={(d) => {
          onStart(d ? dateValue(d) : "");
        }}
        maxDate={parse(end)}
      />
      <DatePicker
        label="Até"
        locale="pt-BR"
        format={{ day: "2-digit", month: "2-digit", year: "numeric" }}
        value={parse(end)}
        onChange={(d) => {
          onEnd(d ? dateValue(d) : "");
        }}
        minDate={parse(start)}
      />
      <Button
        variant="secondary"
        loading={loading}
        onClick={onRefresh}
        aria-label="Atualizar resultados"
      >
        <RefreshCw size={16} aria-hidden="true" />
      </Button>
    </div>
  );
}
export function ProductTile({
  product,
  children,
  action,
  className,
  summary,
  titlePrefix,
  media,
  mediaFallback,
  mediaAccessory,
  analyticsCard,
}: {
  product: Product;
  children?: ReactNode;
  action?: ReactNode;
  className?: string;
  summary?: ReactNode;
  titlePrefix?: ReactNode;
  media?: ReactNode;
  mediaFallback?: ReactNode;
  mediaAccessory?: ReactNode;
  analyticsCard?: { group: string; proof: string };
}) {
  const image =
    isPublicProductImage(product.image) ? (
      <img
        className={s.productImage}
        src={product.image}
        alt={product.name}
        loading="lazy"
        referrerPolicy="no-referrer"
      />
    ) : undefined;
  return (
    <Card
      title={product.name}
      titlePrefix={titlePrefix}
      description={product.description || undefined}
      className={className}
      data-analytics-card={analyticsCard?.group}
      data-analytics-ref={analyticsCard?.proof}
      media={
        mediaAccessory ? (
          <>
            {media ?? image ?? mediaFallback}
            {mediaAccessory}
          </>
        ) : (
          media ?? image ?? mediaFallback
        )
      }
      meta={summary === undefined ? product.category || "Produto" : undefined}
      action={action}
    >
      {summary === undefined ? (
        <div className={s.productDetails}>
          <span className={s.price}>
            {typeof product.price === "number" && Number.isFinite(product.price)
              ? money(product.price)
              : "Consulte o preço"}
          </span>
          <Badge tone="neutral" size="lg">
            {typeof product.stock === "number" && product.stock > 0
              ? `${product.stock} em estoque`
              : "Consulte o estoque"}
          </Badge>
        </div>
      ) : (
        summary
      )}
      {children}
    </Card>
  );
}
export function ExternalAction({
  href,
  children,
  onActivate,
}: {
  href: string;
  children: ReactNode;
  onActivate?: () => void;
}) {
  return (
    <a className={s.externalLink} href={href} target="_blank" rel="noreferrer"
      onClick={onActivate} onAuxClick={(event) => { if (event.button === 1) onActivate?.(); }}>
      {children}
      <ExternalLink size={16} aria-hidden="true" />
    </a>
  );
}

export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel,
  pending,
  error,
  onConfirm,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: string;
  confirmLabel: string;
  pending: boolean;
  error?: string;
  onConfirm: () => Promise<boolean>;
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title={title} description={description}>
        <div className={s.form}>
          {error && (
            <Alert tone="danger" title="Não foi possível concluir">
              {error}
            </Alert>
          )}
          <div className={s.actionsEnd}>
            <DialogClose asChild>
              <Button variant="secondary" disabled={pending}>
                Voltar
              </Button>
            </DialogClose>
            <Button
              variant="danger"
              loading={pending}
              onClick={async () => {
                if (await onConfirm()) onOpenChange(false);
              }}
            >
              {confirmLabel}
            </Button>
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}
