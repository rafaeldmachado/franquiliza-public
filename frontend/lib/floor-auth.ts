import { OidcClient, WebStorageStateStore } from "oidc-client-ts";
import { auth, authorizedApi, oidcSettings } from "./api";

const signinState = "fq.floor.signin";
const signoutState = "fq.floor.signout";
const loginError = "fq.floor.error";
const tokenKey = (storeId: string) => "fq.floor.token." + storeId;
const pendingToken = "fq.floor.pending-token";

export const floorPath = (storeId: string) =>
  "/lista-da-vez/" + encodeURIComponent(storeId);
export const floorApiPath = (storeId: string) =>
  "/stores/" + encodeURIComponent(storeId) + "/queue/floor";

function floorIdentity() {
  return new OidcClient({
    ...oidcSettings(),
    stateStore: new WebStorageStateStore({
      store: window.sessionStorage,
      prefix: "fq.floor.oidc.",
    }),
  });
}

export function floorToken(storeId: string) {
  return sessionStorage.getItem(tokenKey(storeId)) || "";
}

export function clearFloorToken(storeId: string) {
  sessionStorage.removeItem(tokenKey(storeId));
}

export function floorLoginError(storeId: string) {
  const key = loginError + "." + storeId;
  const message = sessionStorage.getItem(key) || "";
  sessionStorage.removeItem(key);
  return message;
}

async function exchange(storeId: string, accessToken: string): Promise<string> {
  const { token } = await authorizedApi(
    floorApiPath(storeId) + "/session",
    accessToken,
    { method: "POST" },
  );
  return token;
}

export async function beginFloorLogin(storeId: string) {
  const demo = process.env.NEXT_PUBLIC_DEMO_TOKEN;
  if (demo) {
    const token = await exchange(storeId, demo);
    sessionStorage.setItem(tokenKey(storeId), token);
    return token;
  }
  await auth().removeUser();
  const request = await floorIdentity().createSigninRequest({
    state: storeId,
    prompt: "login",
    skipUserInfo: true,
  });
  sessionStorage.setItem(signinState, request.state.id);
  window.location.assign(request.url);
  return "";
}

export async function finishFloorSignin() {
  const state = new URLSearchParams(window.location.search).get("state");
  if (!state || state !== sessionStorage.getItem(signinState)) return false;
  sessionStorage.removeItem(signinState);

  const oidc = floorIdentity();
  const user = await oidc.processSigninResponse(window.location.href);
  if (typeof user.userState !== "string" || !user.id_token) {
    throw new Error("A sessão da loja não pôde ser validada.");
  }
  const storeId = user.userState;
  const request = await oidc.createSignoutRequest({
    state: storeId,
    id_token_hint: user.id_token,
  });
  if (!request.state)
    throw new Error("A sessão da loja não pôde ser validada.");

  try {
    const token = await exchange(storeId, user.access_token);
    sessionStorage.setItem(pendingToken, token);
  } catch (error) {
    sessionStorage.setItem(
      loginError + "." + storeId,
      (error as Error).message,
    );
    sessionStorage.removeItem(pendingToken);
  }
  // Close the identity provider session before opening the shared screen.
  sessionStorage.setItem(signoutState, request.state.id);
  window.location.replace(request.url);
  return true;
}

export async function finishFloorSignout() {
  const state = new URLSearchParams(window.location.search).get("state");
  if (!state || state !== sessionStorage.getItem(signoutState)) return false;
  sessionStorage.removeItem(signoutState);
  const token = sessionStorage.getItem(pendingToken);
  sessionStorage.removeItem(pendingToken);
  const response = await floorIdentity().processSignoutResponse(
    window.location.href,
  );
  if (typeof response.userState !== "string") return false;
  const storeId = response.userState;
  if (token) sessionStorage.setItem(tokenKey(storeId), token);
  window.location.replace(floorPath(storeId));
  return true;
}
