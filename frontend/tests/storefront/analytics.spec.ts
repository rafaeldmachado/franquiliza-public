import { expect, test, type Locator, type Page } from "@playwright/test";
import { chooseStore, openMenu, signIn } from "../receiving/purchase-flow";

const shop = "/lojas/vitrine-atividade-e2e";
const direct = "/lojas/consulta-atividade-e2e";
const analytics = /\/api\/v1\/public\/stores\/[^/]+\/analytics$/;

type Activity = {
  seq: number; kind: string; ref?: string; elapsed_ms: number; active_ms: number;
  duration_ms?: number; since_filter_ms?: number; position?: number; quantity?: number; source?: string;
};

function observe(page: Page) {
  const seen = new Map<number, Activity>();
  const starts: string[] = [];
  const sizes: number[] = [];
  const timings: number[] = [];
  const raw: string[] = [];
  page.on("request", (request) => {
    if (!analytics.test(request.url()) || request.method() !== "POST") return;
    raw.push(request.postData() ?? "");
    sizes.push(request.postDataBuffer()?.byteLength ?? 0);
    const data = request.postDataJSON() as { operation: string; visit: string; events?: Activity[] };
    if (data.operation === "start") starts.push(data.visit);
    for (const item of data.events ?? []) seen.set(item.seq, item);
  });
  page.on("requestfinished", (request) => {
    if (analytics.test(request.url())) {
      const timing = request.timing();
      if (timing.responseEnd >= 0) timings.push(timing.responseEnd);
    }
  });
  return { activity: () => [...seen.values()], starts, sizes, timings, raw };
}

function fromProof(ref: string | undefined) {
  if (!ref) return [];
  return JSON.parse(Buffer.from(ref.split(".")[0], "base64url").toString())[1] as string[];
}

async function waitForStart(page: Page) {
  const started = page.waitForResponse((response) => analytics.test(response.url()) && response.status() === 200, { timeout: 8_000 });
  await page.getByRole("button", { name: "Permitir análise" }).click();
  expect((await started).ok()).toBe(true);
}

async function openWhatsApp(page: Page, link: Locator, expected: string) {
  const opened = page.waitForEvent("popup");
  await link.click();
  const popup = await opened;
  await popup.waitForLoadState();
  expect(new URL(popup.url()).searchParams.get("text")).toContain(expected);
  await popup.close();
}

async function placeAtCenter(heading: Locator) {
  await heading.evaluate((element) => element.closest("article")?.scrollIntoView({ block: "center", behavior: "instant" }));
}

async function openReport(page: Page) {
  await page.goto("/");
  await signIn(page, "manager");
  await chooseStore(page, "Vitrine Atividade QA", "vitrine-atividade-e2e");
  const menu = await openMenu(page);
  await menu.getByRole("button", { name: "Vitrine digital", exact: true }).click();
  await page.getByRole("tab", { name: "Atividade", exact: true }).click();
}

test("captures applied interactions, distinguishes settled exposure, and reports activity through the signed-in menu", async ({ page, context }) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await context.route("https://wa.me/**", (route) => route.fulfill({ body: "WhatsApp fixture" }));
  const metrics = observe(page);
  await page.goto(shop);
  await page.getByRole("button", { name: "Agora não" }).click();
  await expect(page.getByRole("button", { name: "Permitir análise" })).toBeVisible();
  expect(metrics.starts).toHaveLength(0);
  await waitForStart(page);
  await expect.poll(() => metrics.activity().some(({ kind }) => kind === "product_initial_view"), { timeout: 8_000 }).toBe(true);
  const sort = page.getByRole("combobox", { name: "Ordenar" });
  await sort.click();
  await page.getByRole("option", { name: "Novidades" }).click();
  await expect(page.getByRole("heading", { name: "Produto de teste 06", exact: true })).toBeAttached();
  await placeAtCenter(page.getByRole("heading", { name: "Produto de teste 06", exact: true }));
  await page.waitForTimeout(80);
  await placeAtCenter(page.getByRole("heading", { name: "Produto de teste 19", exact: true }));
  await expect.poll(() => metrics.activity().some(({ kind, ref }) =>
    kind === "product_scroll_pause" && fromProof(ref)[2] === "Produto de teste 19"), { timeout: 8_000 }).toBe(true);
  expect(metrics.activity().filter(({ kind, ref }) =>
    kind === "product_scroll_pause" && fromProof(ref)[2] === "Produto de teste 06")).toHaveLength(0);

  await page.getByRole("button", { name: "Meninas", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Bermuda Rio", exact: true })).toHaveCount(0);
  const search = page.getByRole("searchbox", { name: "Buscar produtos" });
  await search.fill("conteudo-privado@example.test");
  await expect(page.getByText("Nenhum produto encontrado")).toBeVisible();
  await search.fill("Flora");
  const opener = page.getByRole("button", { name: "Ampliar foto de Vestido Flora" });
  await opener.click();
  const detail = page.getByRole("dialog", { name: "Vestido Flora" });
  await expect(detail).toBeVisible();
  await page.waitForTimeout(400);
  await detail.getByRole("button", { name: /Adicionar Vestido Flora.* · 8,/ }).click();
  await page.keyboard.press("Escape");
  const summary = page.getByRole("group", { name: "Resumo da sacola" });
  await openWhatsApp(page, summary.getByRole("link", { name: "Enviar pelo WhatsApp" }), "1 × Vestido Flora");
  await summary.getByRole("button", { name: "Ver sacola (1)" }).click();
  const bag = page.getByRole("dialog", { name: "Sacola" });
  await bag.getByRole("button", { name: /Aumentar Vestido Flora/ }).click();
  await openWhatsApp(page, bag.getByRole("link", { name: "Enviar pelo WhatsApp" }), "2 × Vestido Flora");
  await bag.getByRole("button", { name: /Diminuir Vestido Flora/ }).click();
  await bag.getByRole("button", { name: /Diminuir Vestido Flora/ }).click();
  await expect(bag.getByText("Sacola vazia")).toBeVisible();
  await expect.poll(() => metrics.activity().map(({ kind }) => kind), { timeout: 8_000 }).toEqual(expect.arrayContaining([
    "filter_applied", "sort_changed", "search_used", "product_open", "product_detail_time",
    "cart_add", "cart_quantity", "cart_remove", "whatsapp_cart_summary", "whatsapp_cart_drawer",
  ]));
  expect(metrics.activity().filter(({ kind }) => kind === "search_used")).toHaveLength(1);
  expect(metrics.activity().filter(({ kind }) => kind === "product_detail_time")).toHaveLength(1);
  const clicked = metrics.activity().find(({ kind }) => kind === "product_open")!;
  expect(clicked.position).toBe(1);
  expect(clicked.since_filter_ms).toBeGreaterThan(0);
  expect(clicked.elapsed_ms).toBeGreaterThanOrEqual(clicked.active_ms);
  const added = metrics.activity().find(({ kind }) => kind === "cart_add")!;
  expect(added.source).toBe("detail");
  expect(fromProof(added.ref)[3]).toContain("8");
  expect(metrics.starts).toHaveLength(1);
  expect(metrics.raw.join(" ")).not.toMatch(/conteudo-privado|wa\.me|5511987654321|Flora/);
  expect(Math.max(...metrics.sizes)).toBeLessThan(16_384);
  expect(metrics.sizes.length).toBeLessThan(20);
  console.log(`Storefront synthetic journey: ${metrics.sizes.length} requests, peak ${Math.max(...metrics.sizes)} B, peak response ${Math.round(Math.max(...metrics.timings))} ms`);

  await openReport(page);
  await expect(page.getByRole("heading", { name: "Da visita à consulta" })).toBeVisible();
  await expect(page.getByText("Vestido Flora · Cor Rosa · 8", { exact: true })).toBeVisible();
  await expect(page.getByText(/desconhecidas/)).toBeVisible();
  await expect(page.getByText("Categoria · Meninas", { exact: true })).toHaveCount(0);
  await expect(page.getByText("Público · Meninas", { exact: true })).toBeVisible();
  await expect(page.getByText(/[1-9]\d* pela sacola · 0 pelo produto/)).toBeVisible();
});

test.describe("mobile privacy and handoff", () => {
  test.use({ viewport: { width: 390, height: 720 }, isMobile: true, hasTouch: true });

  test("respects rejection, retries normal batches after a blocked final send and keeps the consultation working", async ({ page, context }) => {
    await context.route("https://wa.me/**", (route) => route.fulfill({ body: "WhatsApp fixture" }));
    await page.addInitScript(() => {
      const native = window.fetch;
      window.fetch = (input, init) => {
        if (typeof input === "string" && input.endsWith("/analytics") && init?.keepalive) {
          return Promise.reject(new TypeError("Final request blocked by fixture"));
        }
        return native(input, init);
      };
      navigator.sendBeacon = () => false;
    });
    const metrics = observe(page);
    await page.goto(direct);
    await page.getByRole("button", { name: "Agora não" }).tap();
    await page.getByRole("button", { name: "Recusar", exact: true }).tap();
    await page.reload();
    const link = page.getByRole("link", { name: "Consultar produto" });
    await openWhatsApp(page, link, "Camisa Consulta");
    expect(metrics.starts).toHaveLength(0);
    await page.getByRole("button", { name: "Preferências de privacidade" }).tap();
    await waitForStart(page);
    await openWhatsApp(page, link, "Camisa Consulta");
    await expect.poll(() => metrics.activity().some(({ kind }) => kind === "whatsapp_product"), { timeout: 8_000 }).toBe(true);
    expect(metrics.starts).toHaveLength(1);
    expect(metrics.activity().filter(({ kind }) => kind === "whatsapp_product")).toHaveLength(1);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
    await page.getByRole("button", { name: "Preferências de privacidade" }).tap();
    await page.getByRole("button", { name: "Recusar", exact: true }).tap();
    await page.reload();
    await expect(link).toBeVisible();
    expect(metrics.starts).toHaveLength(1);
  });

  test("records settled cards, details, and the exact cart variant and opens the report on mobile", async ({ page, context }) => {
    await context.route("https://wa.me/**", (route) => route.fulfill({ body: "WhatsApp fixture" }));
    const metrics = observe(page);
    await page.goto(shop);
    await page.getByRole("button", { name: "Agora não" }).click();
    await waitForStart(page);
    await page.getByRole("combobox", { name: "Ordenar" }).tap();
    await page.getByRole("option", { name: "Novidades" }).tap();
    const pass = page.getByRole("heading", { name: "Produto de teste 06", exact: true });
    const paused = page.getByRole("heading", { name: "Produto de teste 19", exact: true });
    await expect(pass).toBeAttached();
    await placeAtCenter(pass);
    await page.waitForTimeout(80);
    await placeAtCenter(paused);
    await expect.poll(() => metrics.activity().some(({ kind, ref }) =>
      kind === "product_scroll_pause" && fromProof(ref)[2] === "Produto de teste 19"), { timeout: 8_000 }).toBe(true);
    expect(metrics.activity().some(({ kind, ref }) =>
      kind === "product_scroll_pause" && fromProof(ref)[2] === "Produto de teste 06")).toBe(false);

    await page.getByRole("button", { name: "Meninas", exact: true }).tap();
    const opener = page.getByRole("button", { name: "Ampliar foto de Vestido Flora" });
    await opener.tap();
    const product = page.getByRole("dialog", { name: "Vestido Flora" });
    await page.waitForTimeout(400);
    await product.getByRole("button", { name: /Adicionar Vestido Flora.* · 8,/ }).tap();
    await product.getByRole("button", { name: "Fechar diálogo" }).tap();
    const cart = page.getByRole("group", { name: "Resumo da sacola" });
    await cart.getByRole("button", { name: "Ver sacola (1)" }).tap();
    const drawer = page.getByRole("dialog", { name: "Sacola" });
    await drawer.getByRole("button", { name: /Aumentar Vestido Flora/ }).tap();
    await openWhatsApp(page, drawer.getByRole("link", { name: "Enviar pelo WhatsApp" }), "2 × Vestido Flora");
    await drawer.getByRole("button", { name: /Diminuir Vestido Flora/ }).tap();
    await drawer.getByRole("button", { name: /Diminuir Vestido Flora/ }).tap();
    await expect.poll(() => metrics.activity().map(({ kind }) => kind), { timeout: 8_000 }).toEqual(expect.arrayContaining([
      "filter_applied", "product_open", "product_detail_time", "cart_add", "cart_quantity", "cart_remove", "whatsapp_cart_drawer",
    ]));
    expect(fromProof(metrics.activity().find(({ kind }) => kind === "cart_add")?.ref)[3]).toContain("8");

    await openReport(page);
    await expect(page.getByRole("heading", { name: "Da visita à consulta" })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  });
});
