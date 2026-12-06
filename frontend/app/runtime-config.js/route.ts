export const dynamic = "force-dynamic";

export function GET() {
  const config = { oidcAuthority: process.env.OIDC_AUTHORITY };
  return new Response(`window.__franquilizaRuntimeConfig = ${JSON.stringify(config)};\n`, {
    headers: {
      "Content-Type": "application/javascript; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
    },
  });
}
