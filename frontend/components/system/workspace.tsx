"use client";

import { useState, type ReactNode } from "react";
import Link from "next/link";
import {
  Breadcrumb,
  type BreadcrumbItem,
} from "@/components/arc/breadcrumb/breadcrumb";
import { Menu, PanelLeftClose, PanelLeftOpen } from "lucide-react";
import { Button } from "@/components/arc/button/button";
import {
  Drawer,
  DrawerContent,
  DrawerTrigger,
} from "@/components/arc/drawer/drawer";
import { TitleBarActionsContext } from "./title-bar";
import styles from "./workspace.module.css";

export interface WorkspaceDestination {
  id: string;
  label: string;
  icon: ReactNode;
  /** Use a real destination in product screens. onNavigate is for local workbench views. */
  href?: string;
}
export interface WorkspaceProps {
  title: string;
  breadcrumbs?: BreadcrumbItem[];
  context: ReactNode;
  navigation: WorkspaceDestination[];
  active: string;
  onNavigate?: (id: string) => void;
  account: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
}

/** Shared frame for analytical, operational and configuration screens. No role logic lives here. */
export function Workspace({
  title,
  breadcrumbs = [{ label: "Início", href: "/" }],
  context,
  navigation,
  active,
  onNavigate,
  account,
  actions,
  children,
}: WorkspaceProps) {
  const [titleBarTarget, setTitleBarTarget] = useState<HTMLDivElement | null>(
    null,
  );
  const [collapsed, setCollapsed] = useState(false);
  const [mobileOpen, setMobileOpen] = useState(false);
  const hasMenu = navigation.length > 0 || Boolean(context);
  const navigate = (id: string) => {
    onNavigate?.(id);
    setMobileOpen(false);
  };
  const links = (compact = false) => navigation.length > 0 && (
    <nav className={styles.navigation} aria-label="Navegação principal">
      {navigation.map((item) => (
        <div
          key={item.id}
          className={styles.navItem}
          data-active={item.id === active}
        >
          {item.href ? (
            <Link
              className={styles.navLink}
              href={item.href}
              onNavigate={() => setMobileOpen(false)}
              aria-current={item.id === active ? "page" : undefined}
              title={compact ? item.label : undefined}
            >
              {item.icon}
              <span className={compact ? styles.srOnly : undefined}>
                {item.label}
              </span>
            </Link>
          ) : (
            <Button
              variant="ghost"
              className={styles.navButton}
              aria-current={item.id === active ? "page" : undefined}
              aria-label={item.label}
              title={compact ? item.label : undefined}
              onClick={() => navigate(item.id)}
            >
              {item.icon}
              {!compact && <span>{item.label}</span>}
            </Button>
          )}
        </div>
      ))}
    </nav>
  );
  return (
    <div
      data-fq-system
      className={styles.frame}
      data-collapsed={collapsed}
      data-no-navigation={!hasMenu}
    >
      <a className={styles.skip} href="#workspace-content">
        Ir para conteúdo
      </a>
      {hasMenu && (
        <aside className={styles.sidebar} aria-label="Espaço de trabalho">
          <div className={styles.brand}>{collapsed ? "f." : "franquiliza"}</div>
          {!collapsed && <div className={styles.context}>{context}</div>}
          {links(collapsed)}
          <div className={styles.sidebarFooter}>
            {!collapsed && <div className={styles.account}>{account}</div>}
            <Button
              variant="ghost"
              size="sm"
              aria-label={collapsed ? "Expandir menu" : "Recolher menu"}
              onClick={() => setCollapsed(!collapsed)}
            >
              {collapsed ? (
                <PanelLeftOpen size={16} />
              ) : (
                <PanelLeftClose size={16} />
              )}
            </Button>
          </div>
        </aside>
      )}
      <main id="workspace-content" className={styles.canvas} tabIndex={-1}>
        <header className={styles.header}>
          <div className={styles.heading}>
            {hasMenu && (
              <div className={styles.mobileMenu}>
                <Drawer open={mobileOpen} onOpenChange={setMobileOpen}>
                  <DrawerTrigger asChild>
                    <Button variant="ghost" size="sm" aria-label="Abrir menu">
                      <Menu size={18} />
                    </Button>
                  </DrawerTrigger>
                  <DrawerContent side="left" title="franquiliza" data-fq-system>
                    {context}
                    {links()}
                    <div className={styles.account}>{account}</div>
                  </DrawerContent>
                </Drawer>
              </div>
            )}
            <h1 className={styles.srOnly}>{title}</h1>
            <Breadcrumb
              items={[...breadcrumbs, { label: title }]}
              ariaLabel="Localização"
            />
          </div>
          <div className={styles.actions}>
            {actions}
            <div className={styles.actions} ref={setTitleBarTarget} />
          </div>
        </header>
        <TitleBarActionsContext.Provider value={titleBarTarget}>
          <div className={styles.page}>{children}</div>
        </TitleBarActionsContext.Provider>
      </main>
    </div>
  );
}
