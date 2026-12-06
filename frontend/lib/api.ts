import { UserManager, WebStorageStateStore } from "oidc-client-ts";

declare global {
  interface Window {
    __franquilizaRuntimeConfig?: { oidcAuthority?: string };
  }
}

let manager: UserManager | undefined;
export function oidcSettings() {
  return {
    authority:
      window.__franquilizaRuntimeConfig?.oidcAuthority ||
      process.env.NEXT_PUBLIC_OIDC_AUTHORITY ||
      "http://localhost:8080/realms/franquiliza",
    client_id: "franquiliza-web",
    redirect_uri: window.location.origin + "/auth/callback",
    post_logout_redirect_uri: window.location.origin,
    response_type: "code",
    scope: "openid profile email",
  };
}
export function auth() {
  return (manager ??= new UserManager({
    ...oidcSettings(),
    userStore: new WebStorageStateStore({ store: window.sessionStorage }),
  }));
}
export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}
export async function api(path: string, init: RequestInit = {}) {
  const demo = process.env.NEXT_PUBLIC_DEMO_TOKEN;
  let user = demo ? null : await auth().getUser();
  if (user?.expired) user = await auth().signinSilent();
  return authorizedApi(path, demo || user?.access_token || "", init);
}
export async function authorizedApi(
  path: string,
  token: string,
  init: RequestInit = {},
) {
  const headers = new Headers(init.headers);
  headers.set("Authorization", "Bearer " + token);
  return deviceApi(path, { ...init, headers });
}
// Same-origin request authenticated only by a scoped device cookie.
export async function deviceApi(path: string, init: RequestInit = {}) {
  const headers = new Headers(init.headers);
  if (!headers.has("Content-Type"))
    headers.set("Content-Type", "application/json");
  const r = await fetch("/api/v1" + path, {
    ...init,
    headers,
  });
  if (!r.ok) {
    const e = await r.json().catch(() => ({ detail: "Serviço indisponível" }));
    throw new ApiError(
      typeof e.detail === "string"
        ? e.detail
        : "Verifique os campos informados.",
      r.status,
    );
  }
  return r.json();
}
export const money = (n: number) =>
  new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" }).format(
    n,
  );
