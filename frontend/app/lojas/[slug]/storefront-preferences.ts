import type { FacetOption } from "@/lib/storefront";

const maximumValues = 24;

export function recentFilterValues(key: string, months: number, now = new Date()) {
  const expiry = new Date(now);
  const day = expiry.getUTCDate();
  expiry.setUTCDate(1);
  expiry.setUTCMonth(expiry.getUTCMonth() - months);
  const monthEnd = new Date(Date.UTC(expiry.getUTCFullYear(), expiry.getUTCMonth() + 1, 0));
  expiry.setUTCDate(Math.min(day, monthEnd.getUTCDate()));
  try {
    const data: unknown = JSON.parse(localStorage.getItem(key) || "{}");
    if (typeof data !== "object" || data === null || Array.isArray(data)) return {};
    return Object.fromEntries(Object.entries(data)
      .filter(([value, used]) => (value.startsWith("value:") && value.length <= 126 || /^group:[a-f0-9]{32}$/.test(value)) &&
        typeof used === "number" && used >= expiry.getTime() && used <= now.getTime())
      .sort(([, a], [, b]) => b - a).slice(0, maximumValues)) as Record<string, number>;
  } catch {
    return {};
  }
}

function writeFilterValues(key: string, values: Record<string, number>) {
  localStorage.setItem(key, JSON.stringify(Object.fromEntries(
    Object.entries(values).sort(([, a], [, b]) => b - a).slice(0, maximumValues),
  )));
}

export function migrateFilterValues(key: string, legacyKey: string, months: number) {
  try {
    if (!localStorage.getItem(key) && localStorage.getItem(legacyKey)) {
      writeFilterValues(key, recentFilterValues(legacyKey, months));
      localStorage.removeItem(legacyKey);
    }
  } catch {}
}

export function restoreFilterValues(key: string, months: number, options: FacetOption[]) {
  const stored = recentFilterValues(key, months);
  const aliases = new Set<string>();
  const restored: [string, number][] = [];
  for (const { value, base_value } of options) {
    const legacy = base_value ? stored[base_value] : undefined;
    if (base_value && legacy !== undefined) aliases.add(base_value);
    const timestamp = Math.max(stored[value] ?? 0, legacy ?? 0);
    if (timestamp) restored.push([value, timestamp]);
  }
  const selected = restored.sort(([, a], [, b]) => b - a).slice(0, maximumValues);
  if (aliases.size) {
    for (const value of aliases) delete stored[value];
    try {
      writeFilterValues(key, { ...stored, ...Object.fromEntries(selected) });
    } catch {}
  }
  return selected.map(([value]) => value);
}

export function rememberFilterValues(key: string, months: number, add: string[], remove: string[] = []) {
  const values = recentFilterValues(key, months);
  for (const value of remove) delete values[value];
  for (const value of add) values[value] = Date.now();
  try {
    writeFilterValues(key, values);
  } catch {}
}

export async function photoKey(url: string) {
  const photo = new URL(url, window.location.origin);
  const identity = /\/([a-f\d]{64})\.webp$/.exec(photo.pathname)?.[1] ??
    photo.origin + photo.pathname;
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(identity));
  return Array.from(new Uint8Array(digest).slice(0, 12), (byte) => byte.toString(16).padStart(2, "0")).join("");
}
