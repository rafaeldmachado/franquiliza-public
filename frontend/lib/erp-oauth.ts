/** Compatibility for explicitly configured shared callbacks; new ERP setups use the API directly. */
export function varejonlineCallbackTarget(search: string): string | null {
  const response = new URLSearchParams(search);
  if (!response.get("state")?.startsWith("vo.")) return null;
  const query = new URLSearchParams();
  for (const key of ["code", "state", "error"]) {
    const value = response.get(key);
    if (value) query.set(key, value);
  }
  return "/api/v1/oauth/varejonline/callback?" + query.toString();
}
