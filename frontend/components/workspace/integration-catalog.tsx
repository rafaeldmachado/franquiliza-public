"use client";

import { useId, type ReactNode } from "react";
import Image from "next/image";
import { Badge } from "@/components/arc/badge/badge";
import { Card } from "@/components/arc/card/card";
import s from "./workspace.module.css";

export function IntegrationGroup({
  title,
  children,
}: {
  title: string;
  children: ReactNode;
}) {
  const headingId = useId();
  return (
    <section aria-labelledby={headingId} className={s.integrationGroup}>
      <h2 id={headingId}>{title}</h2>
      <div className={s.integrationGrid}>{children}</div>
    </section>
  );
}

export function IntegrationLogo({ src }: { src: string }) {
  return (
    <Image
      src={src}
      alt=""
      width={40}
      height={40}
      className={s.integrationLogo}
      unoptimized
    />
  );
}

export function UnavailableIntegration({
  title,
  icon,
}: {
  title: string;
  icon?: ReactNode;
}) {
  return (
    <Card
      title={title}
      titlePrefix={icon}
      meta={<Badge tone="neutral">Em breve</Badge>}
    />
  );
}
