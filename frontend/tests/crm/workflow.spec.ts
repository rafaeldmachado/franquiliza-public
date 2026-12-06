import { expect, test, type Page } from "@playwright/test";

async function signIn(page: Page, user: string) {
  await page.goto("/crm?store_id=crm-centro");
  await page.getByRole("button", { name: "Entrar com sua conta" }).click();
  await page.locator("#username").fill(user);
  await page.locator("#password").fill("crm-fixture-only");
  await page.locator("#kc-login").click();
  await expect(
    page.getByRole("tab", { name: "Mapa de clientes" }),
  ).toBeVisible();
}

async function fits(page: Page) {
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(page.viewportSize()!.width);
}

test("owner opens the same ERP relationship profile from all CRM areas", async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 1440, height: 960 });
  await signIn(page, "gestora");
  await expect(page.getByText("Recorrência da carteira")).toBeVisible();
  await page
    .getByRole("button", { name: "Cliente Sintética", exact: true })
    .first()
    .click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("Compras e devoluções")).toBeVisible();
  await expect(
    dialog.getByText("Nome cadastral Nome cadastral de teste"),
  ).toBeVisible();
  await expect(
    dialog.getByText("Última consulta concluída", { exact: false }),
  ).toBeVisible();
  await dialog.locator("summary").filter({ hasText: "Desconto" }).click();
  await expect(
    dialog.getByText("Camiseta de teste", { exact: false }),
  ).toBeVisible();
  await dialog.getByRole("button", { name: "Atualizar dados" }).click();
  await expect(
    dialog.getByText("Última consulta concluída", { exact: false }),
  ).toBeVisible();
  await dialog.getByRole("button", { name: "Mais antigas" }).click();
  await expect(
    dialog.getByRole("button", { name: "Compras anteriores" }),
  ).toBeEnabled();
  expect((await dialog.boundingBox())?.width).toBeGreaterThan(650);
  await page.screenshot({ path: testInfo.outputPath("customer-desktop.png") });
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await page.getByRole("tab", { name: "Plano de ação" }).click();
  const pending = page
    .getByRole("listitem")
    .filter({ hasText: "Mensagem recebida sem resposta" });
  await pending.getByRole("button", { name: "Ver cliente" }).click();
  await expect(dialog.getByText("Compras e devoluções")).toBeVisible();
  await dialog.getByRole("button", { name: "Fechar diálogo" }).click();
  await pending.getByRole("button", { name: "Abrir conversa" }).click();
  await page.getByRole("button", { name: "Ver cliente" }).click();
  await expect(dialog.getByText("Compras e devoluções")).toBeVisible();
  await fits(page);
});

test("seller uses mobile portfolio, action plan, inbox and draft", async ({
  page,
}, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await signIn(page, "vendedora");
  await expect(page.getByRole("tab", { name: "Configuração" })).toHaveCount(0);
  await expect(
    page.getByRole("button", { name: "Integrações", exact: true }),
  ).toHaveCount(0);
  const customer = page.getByRole("button", {
    name: "Cliente Sintética",
    exact: true,
  });
  await expect(customer).toHaveCount(1);
  await customer.click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByText("Compras e devoluções")).toBeVisible();
  await expect(
    dialog.getByRole("button", { name: "Atualizar dados" }),
  ).toHaveCount(0);
  await fits(page);
  await page.screenshot({ path: testInfo.outputPath("customer-mobile.png") });
  await dialog.getByRole("button", { name: "Fechar diálogo" }).click();
  await page.getByRole("tab", { name: "Plano de ação" }).click();
  await expect(
    page.getByText("Mensagem recebida sem resposta", { exact: true }),
  ).toBeVisible({ timeout: 5_000 });
  await fits(page);
  await page.getByRole("tab", { name: "Comunicações" }).click();
  await page
    .getByRole("button", { name: "Cliente Sintética", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: "Voltar às conversas" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Mensagens anteriores" }).click();
  await expect(
    page.getByRole("button", { name: "Mensagens mais recentes" }),
  ).toBeEnabled();
  await page.getByRole("button", { name: "Mensagens mais recentes" }).click();
  await page.getByRole("button", { name: "Sugerir rascunho" }).click();
  await expect(page.getByRole("textbox", { name: "Mensagem" })).toHaveValue(
    "Oi! O que você está procurando?",
  );
  await page
    .getByRole("textbox", { name: "Mensagem" })
    .fill("Quer que eu mostre opções pra você? 🙂");
  await page.getByRole("button", { name: "Enviar mensagem" }).click();
  await expect(
    page.getByRole("status").filter({ hasText: "Aceita pelo provedor" }),
  ).toBeVisible();
  await expect(
    page.getByText("Quer que eu mostre opções pra você? 🙂", { exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Minha escrita" }).click();
  await expect(
    page.getByRole("dialog").getByText("1 rascunho enviado"),
  ).toBeVisible();
  await fits(page);
});

test("manager browses full scoped totals and independent communications cards", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 960 });
  let summaries = 0;
  page.on("request", (request) => {
    if (request.url().includes("include_summary=true")) summaries++;
  });
  await signIn(page, "gerente");
  await page
    .getByRole("searchbox", { name: "Buscar clientes" })
    .fill("Carteira Série");
  await expect(page.getByText("125 clientes", { exact: true })).toBeVisible();
  const totalRequests = summaries;
  await page.getByRole("button", { name: "Próxima", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Anterior", exact: true }),
  ).toBeEnabled();
  await expect(
    page.getByRole("table", { name: "Carteira de clientes" }).getByRole("row"),
  ).toHaveCount(51);
  expect(summaries).toBe(totalRequests);
  await page.getByRole("button", { name: "Integrações", exact: true }).click();
  const communications = page.getByRole("region", { name: "Comunicações" });
  const meta = communications
    .getByRole("article")
    .filter({ hasText: "WhatsApp Business" });
  await expect(meta.getByText("Conectado", { exact: true })).toBeVisible();
  await expect(
    meta.getByRole("button", { name: "Verificar conexão" }),
  ).toBeVisible();
  await meta.getByRole("button", { name: "Modelos e uso da Meta" }).click();
  await expect(
    meta.getByText("Modelos oficiais", { exact: true }),
  ).toBeVisible();
  await expect(
    meta.getByText("Uso da Meta na rede", { exact: true }),
  ).toHaveCount(0);
  for (const title of ["WhatsApp via QR", "SMS", "Instagram"]) {
    const card = communications.getByRole("article").filter({ hasText: title });
    await expect(card.getByText("Em breve")).toBeVisible();
    await expect(card.getByRole("button")).toHaveCount(0);
  }
  await expect(page.getByText("BigDataCorp", { exact: true })).toHaveCount(0);
  await expect(page.locator("body")).not.toContainText(
    /CRM_(WAHA|META|LLM)_|CREDENTIAL_KEY|VAREJONLINE_CLIENT_/,
  );
});

test("owner sees BigDataCorp in Integrações and whole unavailable CRM sections", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1440, height: 960 });
  await page.route("**/api/v1/stores/*/crm/channels", async (route) => {
    const response = await route.fetch();
    const channels = await response.json();
    await route.fulfill({
      response,
      json: channels.map((channel: object) => ({
        ...channel,
        available: false,
      })),
    });
  });
  await page.route("**/api/v1/stores/*/crm/configuration", async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: {
        ...(await response.json()),
        draft_available: false,
        draft_enabled: false,
      },
    });
  });
  await signIn(page, "gestora");
  await page.getByRole("tab", { name: "Comunicações" }).click();
  await expect(page.getByRole("tabpanel").getByText("Em breve")).toBeVisible();
  await expect(page.getByText("Caixa de entrada")).toHaveCount(0);
  await page.getByRole("tab", { name: "Configuração" }).click();
  await expect(page.getByRole("tabpanel").getByText("Em breve")).toBeVisible();
  await expect(page.getByText("Permitir rascunhos nesta loja")).toHaveCount(0);
  await expect(page.getByText("BigDataCorp", { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Integrações", exact: true }).click();
  const card = page.getByRole("article").filter({ hasText: "BigDataCorp" });
  await expect(card.getByLabel("AccessToken")).toBeVisible();
  await card.getByRole("button", { name: "Consultar uso" }).click();
  await expect(card.getByRole("status")).toContainText("consultas");
  await page.route(
    "**/api/v1/tenants/*/integrations/bigdatacorp",
    async (route) => {
      const response = await route.fetch();
      await route.fulfill({
        response,
        json: { ...(await response.json()), available: false },
      });
    },
  );
  await page.getByRole("button", { name: "CRM", exact: true }).click();
  await expect(page.getByText("Recorrência da carteira")).toBeVisible();
  await page.getByRole("button", { name: "Integrações", exact: true }).click();
  await expect(card.getByText("Em breve")).toBeVisible();
  await expect(card.getByRole("button")).toHaveCount(0);
  await expect(card.getByLabel("AccessToken")).toHaveCount(0);
  await expect(page.locator("body")).not.toContainText(
    /BDC_IDENTITY_KEY|CREDENTIAL_KEY|Instruções de configuração/,
  );
});
