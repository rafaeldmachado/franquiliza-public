import assert from "node:assert/strict";
import test from "node:test";
import { varejonlineCallbackTarget } from "../lib/erp-oauth.ts";

test("ERP responses reach the server callback with the original code and state", () => {
  const result = new URL(
    varejonlineCallbackTarget("?code=a%2Bb&state=vo.random-nonce"),
    "https://app.franquiliza.com.br",
  );
  assert.equal(result.pathname, "/api/v1/oauth/varejonline/callback");
  assert.equal(result.searchParams.get("code"), "a+b");
  assert.equal(result.searchParams.get("state"), "vo.random-nonce");
});
test("normal app sign-in responses stay with the OIDC client", () => {
  for (const query of [
    "?code=login-code&state=oidc-random-state",
    "?code=login-code",
    "?state=",
    "",
  ]) {
    assert.equal(varejonlineCallbackTarget(query), null);
  }
});
test("provider cancellation reaches the ERP server and strips unrelated redirects", () => {
  const result = new URL(
    varejonlineCallbackTarget(
      "?state=vo.random-nonce&error=access_denied&redirect_uri=https://evil.example&error_description=private",
    ),
    "https://app.franquiliza.com.br",
  );
  assert.deepEqual([...result.searchParams.keys()].sort(), ["error", "state"]);
  assert.equal(result.searchParams.get("error"), "access_denied");
  assert.equal(result.origin, "https://app.franquiliza.com.br");
});
