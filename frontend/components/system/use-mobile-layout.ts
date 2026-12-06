"use client";
import { useSyncExternalStore } from "react";
const query = "(max-width: 640px)";
const subscribe = (notify: () => void) => {
  const media = window.matchMedia(query);
  media.addEventListener("change", notify);
  return () => media.removeEventListener("change", notify);
};
const read = () => window.matchMedia(query).matches;
const server = () => false;
export const useMobileLayout = () =>
  useSyncExternalStore(subscribe, read, server);
