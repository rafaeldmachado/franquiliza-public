import { test, expect } from "@playwright/test";
const store = process.env.BI_TEST_STORE || "fixture";
const route = (topic: string) => `/gestao/${topic}?store_id=${store}`;

// Optional proxy to a separately isolated local BFF; never used against production.
test.beforeEach(async ({ page }) => {
  const origin = process.env.BI_TEST_API_PROXY;
  if (!origin) return;
  if (!["127.0.0.1", "localhost"].includes(new URL(origin).hostname))
    throw new Error("BFF proxy must be loopback");
  const token = process.env.BI_TEST_API_TOKEN;
  if (!token) throw new Error("Local BFF test token required");
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request(),
      url = new URL(request.url());
    const response = await page.request.fetch(
      origin + url.pathname + url.search,
      {
        method: request.method(),
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
          ...(request.headers()["idempotency-key"]
            ? { "Idempotency-Key": request.headers()["idempotency-key"] }
            : {}),
        },
        data: request.postDataBuffer() ?? undefined,
      },
    );
    await route.fulfill({ response });
  });
});

test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: "wait" });
});

for (const viewport of [
  { width: 1512, height: 1050 },
  { width: 390, height: 844 },
]) {
  test(`real fixture sales and client views at ${viewport.width}px`, async ({
    page,
  }) => {
    await page.setViewportSize(viewport);
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(error.message));
    await page.goto(route("sales"));
    await expect(
      page.getByText("Base real de teste · Grafana", { exact: true }),
    ).toBeVisible();
    await expect(
      page.locator("article").filter({ hasText: "Atendimentos" }),
    ).toContainText("777");
    await expect(
      page.locator("article").filter({ hasText: "Vendas líquidas" }),
    ).toContainText("305.616,96");
    await expect(
      page.getByRole("heading", {
        name: "Ritmo de vendas do dia",
        exact: true,
      }),
    ).toBeVisible();
    const monthlyForecast = page.getByRole("region", {
      name: "Mês até agora e previsão de fechamento",
      exact: true,
    });
    await expect(
      monthlyForecast.getByText("Ano anterior ajustado", { exact: true }),
    ).toBeVisible();
    for (const heading of [
      "Fechamento projetado",
      "Mês vs. mês anterior",
      "Vendas por coleção / estação",
      "Vendas por coleção / ano",
      "Recebíveis por prazo",
    ]) {
      await expect(
        page.getByRole("heading", { name: heading, exact: true }).first(),
      ).toBeAttached();
    }
    const price = page.getByRole("region", { name: "Preço médio por semana", exact: true });
    const units = page.getByRole("region", { name: "PA por semana", exact: true });
    const ticket = page.getByRole("region", { name: "Ticket médio por semana", exact: true });
    const attendances = page.getByRole("region", { name: "Atendimentos por semana", exact: true });
    await expect(attendances.getByRole("img", { name: /^Atendimentos por semana\./ })).toBeVisible();
    if (viewport.width > 640) {
      expect((await price.boundingBox())!.y).toBeCloseTo((await units.boundingBox())!.y);
      expect((await ticket.boundingBox())!.y).toBeCloseTo((await attendances.boundingBox())!.y);
      expect((await attendances.boundingBox())!.x).toBeGreaterThan((await ticket.boundingBox())!.x);
    }
    await expect(attendances.getByRole("button", { name: "Por hora", exact: true })).toHaveAttribute("aria-pressed", "true");
    await attendances.getByRole("button", { name: "Dados", exact: true }).click();
    await expect(attendances.getByRole("columnheader", { name: /Por hora/ })).toBeVisible();
    await attendances.getByRole("button", { name: "Total semanal", exact: true }).click();
    await expect(attendances.getByRole("columnheader", { name: /Total semanal/ })).toBeVisible();

    const histogram = page.getByRole("region", {
      name: "Como se distribuem as compras",
      exact: true,
    });
    await histogram
      .getByRole("button", { name: "Valor vendido", exact: true })
      .click();
    await expect(
      histogram.getByText("Valor acumulado", { exact: true }),
    ).toBeVisible();
    await histogram.getByRole("button", { name: "Dados", exact: true }).click();
    await expect(histogram.getByRole("table")).toBeVisible();
    await page
      .getByRole("tab", { name: "Resultados por vendedor no mês", exact: true })
      .click();
    await expect(
      page.getByRole("columnheader", { name: /Cadastro completo/ }),
    ).toBeVisible();
    await page
      .getByRole("combobox", { name: "Agrupar sortimento por", exact: true })
      .click();
    await page.getByRole("option", { name: "MARCA", exact: true }).click();
    await expect(
      page.getByRole("heading", {
        name: "Desempenho do sortimento",
        exact: true,
      }),
    ).toBeVisible();
    await page.evaluate(() => scrollTo(0, 0));
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBeTruthy();
    await page.screenshot({ path: `test-results/sales-${viewport.width}.png` });
    await page.goto(route("customers"));
    await expect(
      page.locator("article").filter({ hasText: "Liberados para contato" }),
    ).toContainText("947");
    const first = page.getByRole("button", { name: /^Cliente / }).first();
    await first.click();
    await expect(page.getByRole("dialog")).toBeVisible();
    await expect(
      page.getByRole("heading", { name: "Registrar abordagem", exact: true }),
    ).toBeVisible();
    await page
      .getByRole("button", { name: "Fechar painel", exact: true })
      .click();
    for (const tab of [
      "Próximas ações",
      "Buscar cliente",
      "Histórico",
      "Retorno às compras",
    ]) {
      await page.getByRole("tab", { name: tab, exact: true }).click();
      await expect(
        page.getByText("Não foi possível carregar os dados", { exact: true }),
      ).toHaveCount(0);
    }
    await expect(
      page.getByRole("heading", {
        name: "Retorno às compras: coortes maduras",
        exact: true,
      }),
    ).toBeVisible();
    await page
      .getByRole("tab", { name: "Fila para contato", exact: true })
      .click();
    await expect(
      page.locator("article").filter({ hasText: "Liberados para contato" }),
    ).toContainText("947");
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBeTruthy();
    await page.screenshot({
      path: `test-results/customers-${viewport.width}.png`,
    });
    if (viewport.width === 390) {
      await page
        .getByRole("button", { name: /^Filtros de Relacionamento/ })
        .click();
      await page.getByRole("combobox", { name: "Visão do dashboard" }).click();
      await page.getByRole("option", { name: "Vendas", exact: true }).click();
      await expect(page).toHaveURL(/gestao\/sales/);
    }
    await page.goto(route("working-capital"));
    await expect(
      page.getByRole("heading", {
        name: "Capital de giro · trajetória contratual",
        exact: true,
      }),
    ).toBeVisible();
    await expect(
      page.locator("article").filter({
        has: page.getByText("Movimento bancário acumulado", { exact: true }),
      }),
    ).not.toContainText("Indisponível");
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    ).toBeTruthy();
    expect(errors).toEqual([]);
    await page.screenshot({
      path: `test-results/working-capital-${viewport.width}.png`,
    });
  });
}

test("store opening hours save weekday changes and a midnight date exception", async ({ page }) => {
  const scheduleStore = process.env.BI_TEST_MANAGER_STORE || "manager-store";
  await page.clock.setFixedTime(new Date("2026-12-04T12:00:00-03:00"));
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/?view=settings&store_id=${scheduleStore}`);
  await expect(page.getByRole("heading", { name: "Horários por dia da semana" })).toBeVisible();
  const monday = page.getByRole("combobox", { name: "Segunda-feira", exact: true });
  await monday.click();
  await page.getByRole("option", { name: "Horário próprio", exact: true }).click();
  await page.getByLabel("Abertura · Segunda-feira", { exact: true }).fill("10:30");
  await page.getByLabel("Fechamento · Segunda-feira", { exact: true }).fill("21:30");
  const sunday = page.getByRole("combobox", { name: "Domingo", exact: true });
  await sunday.click();
  await page.getByRole("option", { name: "Fechado", exact: true }).click();
  const existing = page.getByRole("button", { name: "Remover exceção 1", exact: true });
  if (await existing.isVisible()) await existing.click();
  await page.getByRole("button", { name: "Adicionar exceção", exact: true }).click();
  const exceptionDate = page.getByRole("button", { name: "Data da exceção 1", exact: true });
  await exceptionDate.click();
  await page.getByRole("gridcell", { name: /23 de dezembro de 2026/ }).click();
  await page.getByLabel("Abertura · Exceção 1", { exact: true }).fill("10:00");
  await page.getByLabel("Fechamento · Exceção 1", { exact: true }).fill("24:00");
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.getByRole("button", { name: "Salvar dados da loja", exact: true }).click();
  await expect(page.getByText("Alterações salvas", { exact: true })).toBeVisible();

  await page.setViewportSize({ width: 1512, height: 1050 });
  await page.reload();
  await expect(page.getByLabel("Abertura · Segunda-feira", { exact: true })).toHaveValue("10:30");
  await expect(sunday).toContainText("Fechado");
  await expect(exceptionDate).toContainText("23/12/2026");
  await expect(page.getByLabel("Fechamento · Exceção 1", { exact: true })).toHaveValue("24:00");
});

test("the product KPI rail keeps independent headline numbers and topic dates", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto(route("sales"));
  const indicators = page.getByRole("tablist", { name: "Indicadores" });
  const sales = indicators.getByRole("tab", { name: /^Vendas/ });
  await expect(sales).toContainText("94.670,84");
  await expect(sales).toContainText("Receita diária no mês");
  const plots = indicators.locator("[data-kpi-trend] svg.recharts-surface");
  await expect(plots).toHaveCount(5);
  const salesTrend = sales.locator("[data-kpi-trend]");
  await expect
    .poll(async () => {
      const [plot, card] = await Promise.all([
        salesTrend.boundingBox(),
        sales.boundingBox(),
      ]);
      return plot && card ? plot.height / card.height : 0;
    })
    .toBeGreaterThan(0.95);
  await expect(salesTrend.locator("linearGradient stop")).toHaveCount(2);
  const stock = indicators.getByRole("tab", { name: /^Estoques/ });
  await expect(stock).toContainText("33,2%");
  await expect(stock).toContainText("Grupos com saldo · máximos diários");
  const stockCurve = stock.locator("path.recharts-area-curve");
  await expect
    .poll(async () => {
      const [curve, card] = await Promise.all([
        stockCurve.boundingBox(),
        stock.boundingBox(),
      ]);
      return curve && card ? curve.width / card.width : 0;
    })
    .toBeGreaterThan(0.9);
  const heading = page.getByRole("heading", { name: "Ritmo de vendas do dia" });
  await expect(heading).toBeVisible();
  expect((await heading.boundingBox())!.y).toBeLessThan(440);
  await page.getByRole("button", { name: /^Período:/ }).click();
  const calendar = page.getByRole("dialog", { name: "Período", exact: true });
  await calendar
    .getByRole("button", { name: "Mês passado", exact: true })
    .click();
  await calendar.getByRole("button", { name: "Aplicar", exact: true }).click();
  await expect(
    page.locator("article").filter({ hasText: "Atendimentos" }),
  ).toContainText("413");
  await expect(sales).toContainText("94.670,84");
  await stock.click();
  await expect(
    page.getByRole("heading", { name: "Saúde do estoque por valor" }),
  ).toBeVisible();
  await sales.click();
  await expect(page.getByRole("button", { name: /^Período:/ })).toContainText(
    "out.",
  );
});

test("the mobile dashboard mounts a single detail and restores its KPI focus", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/gestao?store_id=${store}`);
  const overview = page.getByRole("group", {
    name: "Indicadores",
    exact: true,
  });
  const cash = overview.getByRole("button", { name: /^Financeiro/ });
  const sales = overview.getByRole("button", { name: /^Vendas/ });
  await expect(cash).toBeVisible();
  await expect(sales).toContainText("94.670,84");
  const heading = page.getByRole("heading", { name: "Ritmo de vendas do dia" });
  await expect(heading).toHaveCount(0);
  await sales.click();
  await expect(heading).toBeVisible();
  await page.getByRole("button", { name: /^Filtros de Vendas/ }).click();
  const sheet = page.getByRole("dialog", { name: "Filtros de Vendas" });
  await expect(sheet.getByRole("button", { name: /^Período:/ })).toBeVisible();
  await sheet.getByRole("button", { name: "Concluir", exact: true }).click();
  await page.getByRole("button", { name: "Voltar aos indicadores" }).click();
  await expect(sales).toBeFocused();
  await expect(heading).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    390,
  );
});

test("financial and stock panels distinguish verified evidence from unavailable figures", async ({
  page,
}) => {
  await page.goto(route("cash"));
  const indicators = page.getByRole("tablist", { name: "Indicadores" });
  await expect(
    indicators.getByRole("tab", { name: /^Financeiro/ }),
  ).toContainText("Indisponível");
  const projection = page.getByRole("region", {
    name: "Saldo de caixa projetado",
  });
  await expect(
    projection.getByText("Projeção indisponível", { exact: true }),
  ).toBeVisible();
  await expect(
    projection.getByRole("img", { name: /^Saldo de caixa projetado\./ }),
  ).toHaveCount(0);
  await expect(
    page.locator("article").filter({ hasText: "Saldo escriturado bancário" }),
  ).toContainText("30.982,07");

  await indicators.getByRole("tab", { name: /^Capital de giro/ }).click();
  await expect(
    indicators.getByRole("tab", { name: /^Capital de giro/ }),
  ).toContainText("Carteira parcial");
  await expect(
    page.getByRole("region", { name: "Caixa + receber − pagar" }),
  ).toContainText("Indisponível");
  await expect(
    page.getByRole("region", {
      name: "Capital de giro · trajetória contratual",
    }),
  ).toBeVisible();

  await indicators.getByRole("tab", { name: /^Estoques/ }).click();
  const stock = page.getByRole("region", {
    name: "Saúde do estoque por valor",
  });
  await expect(stock).toContainText("33,2%");
  await expect(stock).toContainText("19/11/2026");
});

test("a manager sees only authorized tabs and the BFF rejects a finance deep link", async ({
  page,
}) => {
  const managerStore = process.env.BI_TEST_MANAGER_STORE;
  const token = process.env.BI_TEST_API_TOKEN;
  test.skip(!managerStore || !token, "Requires the isolated manager fixture");
  const url = new URLSearchParams({ store_id: managerStore! });
  await page.goto(`/gestao/cash?${url}`);
  const indicators = page.getByRole("tablist", { name: "Indicadores" });
  await expect(indicators.getByRole("tab")).toHaveCount(3);
  await expect(indicators.getByRole("tab", { name: /^Vendas/ })).toBeVisible();
  await expect(
    indicators.getByRole("tab", { name: /^Financeiro|^Capital de giro/ }),
  ).toHaveCount(0);
  await expect(
    page.getByText("Visão fora do seu acesso", { exact: true }),
  ).toBeVisible();

  const status = await page.evaluate(
    async ({ id, auth }) => {
      const response = await fetch(
        `/api/v1/stores/${encodeURIComponent(id)}/bi/cash?start=2026-11-19&end=2026-11-25`,
        { headers: { Authorization: `Bearer ${auth}` } },
      );
      return response.status;
    },
    { id: managerStore!, auth: token! },
  );
  expect(status).toBe(403);
});

test("shared contact creation and append-only void work through the UI and BFF", async ({
  page,
}) => {
  await page.goto(route("customers"));
  await page
    .getByRole("button", { name: /^Cliente / })
    .first()
    .click();
  const drawer = page.getByRole("dialog");
  await drawer.getByLabel(/Quando ·/).fill("2026-11-18T18:50");
  await drawer
    .getByLabel("Próxima ação", { exact: true })
    .fill("Verificação local da interface, sem envio");
  const created = page.waitForResponse(
    (r) => r.request().method() === "POST" && r.url().endsWith("/contacts"),
  );
  await drawer
    .getByRole("button", { name: "Registrar abordagem", exact: true })
    .click();
  expect((await created).status()).toBe(200);
  await expect(drawer).not.toBeVisible();
  await page.getByRole("tab", { name: "Histórico", exact: true }).click();
  await page
    .getByRole("button", { name: /^Revisar Cliente / })
    .first()
    .click();
  await drawer.getByLabel("Anular esta abordagem", { exact: true }).check();
  await drawer
    .getByLabel("Motivo da correção ou anulação", { exact: true })
    .fill("Teste concluído; nenhuma abordagem real enviada");
  const revised = page.waitForResponse(
    (r) => r.request().method() === "POST" && r.url().endsWith("/revisions"),
  );
  await drawer
    .getByRole("button", { name: "Salvar correção", exact: true })
    .click();
  expect((await revised).status()).toBe(200);
  await expect(drawer).not.toBeVisible();
  await expect(
    page.getByRole("button", { name: /^Revisar Cliente / }),
  ).toHaveCount(0);
  await page
    .getByRole("tab", { name: "Fila para contato", exact: true })
    .click();
  await expect(
    page.locator("article").filter({ hasText: "Liberados para contato" }),
  ).toContainText("947");
});
