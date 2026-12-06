"use client";
import { createContext, useContext, type ReactNode } from "react";
import { createPortal } from "react-dom";
/** undefined = outside the app frame; null = frame mounting its title-bar action slot. */
export const TitleBarActionsContext = createContext<
  HTMLElement | null | undefined
>(undefined);
export function useTitleBarActions() {
  return useContext(TitleBarActionsContext);
}
export function TitleBarActions({ children }: { children: ReactNode }) {
  const target = useTitleBarActions();
  return target ? createPortal(children, target) : null;
}
