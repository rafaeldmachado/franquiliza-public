import {
  expect,
  test,
  type BrowserContext,
  type Page,
  type TestInfo,
} from "@playwright/test";

const floorPath = "/lista-da-vez/queue-e2e";
const nextSeller = (page: Page) =>
  page.getByRole("region", { name: "Próximo atendimento" });

async function signIn(page: Page, button: string, user: string) {
  await page.getByRole("button", { name: button }).click();
  await page.locator("#username").fill(user);
  await page.locator("#password").fill("local-queue-e2e");
  await page.locator("#kc-login").click();
}

async function checkIn(page: Page, name: string) {
  await page.getByRole("combobox", { name: "Vendedor para check-in" }).click();
  await page.getByRole("option", { name, exact: true }).click();
  await page.getByRole("button", { name: "Fazer check-in" }).click();
  await expect(page.getByRole("listitem", { name })).toBeVisible();
}

async function noOverflow(page: Page) {
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(page.viewportSize()!.width);
}

// Keep verified states visible for the recording after the browser paints.
const holdForVideo = (page: Page) => page.waitForTimeout(350);

async function saveRecording(
  context: BrowserContext,
  page: Page | undefined,
  testInfo: TestInfo,
  name: string,
) {
  await context.close();
  const video = page?.video();
  if (!video) return;
  const path = testInfo.outputPath(name + ".webm");
  await video.saveAs(path);
  await testInfo.attach(name, { path, contentType: "video/webm" });
}

test("shared floor session, queue transitions and store audit", async ({
  browser,
  baseURL,
}, testInfo) => {
  const errors: string[] = [];
  const watch = (page: Page) =>
    page.on("pageerror", (error) => errors.push(error.message));
  const desktop = { width: 1280, height: 800 };
  const mobile = { width: 390, height: 844 };
  const raw = testInfo.outputPath("raw");
  const admin = await browser.newContext({
    baseURL,
    viewport: desktop,
    recordVideo: { dir: raw, size: desktop },
  });
  let auditPage: Page | undefined;
  try {
    const settings = await admin.newPage();
    watch(settings);
    await test.step("Admin saves and audits the store configuration", async () => {
      await settings.goto("/?view=queue&store_id=queue-e2e");
      await signIn(settings, "Entrar com sua conta", "gestora");
      await settings
        .getByRole("button", { name: "Lista da vez", exact: true })
        .click();
      await settings.getByRole("tab", { name: "Configuração" }).click();
      await expect(
        settings.getByRole("heading", { name: "Configurações da fila" }),
      ).toBeVisible();
      await settings
        .getByRole("spinbutton", { name: /Hora de reinício/ })
        .fill("3");
      await settings.getByRole("button", { name: "Adicionar motivo" }).click();
      await settings
        .getByRole("group", { name: "Novo motivo" })
        .getByRole("textbox", { name: "Nome do motivo" })
        .fill("Reserva");
      const reservation = settings.getByRole("group", {
        name: "Reserva",
        exact: true,
      });
      await reservation.getByRole("combobox", { name: "Resultado" }).click();
      await settings
        .getByRole("option", { name: "Com sucesso", exact: true })
        .click();
      await reservation
        .getByRole("combobox", { name: "Observação", exact: true })
        .click();
      await settings
        .getByRole("option", { name: "Sem observação", exact: true })
        .click();
      await reservation
        .getByRole("combobox", { name: "Posição após atendimento" })
        .click();
      await settings
        .getByRole("option", { name: "Manter a posição", exact: true })
        .click();
      await settings
        .getByRole("button", { name: "Salvar configuração" })
        .click();
      await expect(
        settings.getByRole("button", { name: "Salvar configuração" }),
      ).toBeDisabled();
      await noOverflow(settings);
      await settings.getByRole("tab", { name: "Histórico" }).click();
      await expect(settings.getByText("Configuração alterada")).toBeVisible();
      await expect(
        settings.getByText("Hora de reinício · 2h → 3h"),
      ).toBeVisible();
      const openFloor = settings.getByRole("link", {
        name: "Abrir tela da loja",
      });
      await expect(openFloor).toHaveAttribute("href", floorPath);
      await expect(openFloor).toHaveAttribute("target", "_blank");
      await noOverflow(settings);
      await holdForVideo(settings);
    });
    await settings.close();
    const settingsPath = testInfo.outputPath("01-configuracao.webm");
    await settings.video()!.saveAs(settingsPath);
    await testInfo.attach("01-configuracao", {
      path: settingsPath,
      contentType: "video/webm",
    });

    await test.step("Keycloak rejects an authenticated user outside the store", async () => {
      const stranger = await browser.newContext({
        baseURL,
        viewport: mobile,
        recordVideo: { dir: raw, size: mobile },
      });
      const denied = await stranger.newPage();
      watch(denied);
      try {
        await denied.goto(floorPath);
        await signIn(denied, "Entrar na loja", "visitante");
        await expect(
          denied.getByText(
            "Sua conta não tem acesso à Lista da vez desta loja",
          ),
        ).toBeVisible();
        await expect(
          denied.getByRole("heading", { name: "Ordem de atendimento" }),
        ).toHaveCount(0);
        await holdForVideo(denied);
      } finally {
        await saveRecording(stranger, denied, testInfo, "02-acesso-bloqueado");
      }
    });

    await test.step("On mobile, sellers use one floor-only credential and undo a no-sale outcome", async () => {
      const floor = await browser.newContext({
        baseURL,
        viewport: mobile,
        isMobile: true,
        hasTouch: true,
        recordVideo: { dir: raw, size: mobile },
      });
      const page = await floor.newPage();
      watch(page);
      try {
        await page.goto(floorPath);
        await signIn(page, "Entrar na loja", "operador");
        await expect(
          page.getByText("Sessão aberta por Operador QA"),
        ).toBeVisible();
        expect(
          await page.evaluate(async () => {
            const token = sessionStorage.getItem("fq.floor.token.queue-e2e");
            const response = await fetch("/api/v1/me", {
              headers: { Authorization: "Bearer " + token },
            });
            return (
              token?.startsWith("floor.") &&
              response.status === 401 &&
              !Object.keys(sessionStorage).some((key) =>
                key.startsWith("oidc.user:"),
              )
            );
          }),
        ).toBe(true);

        // A second tab must prompt for Keycloak credentials after a floor-only login.
        const sso = await floor.newPage();
        await sso.goto("/");
        await sso.getByRole("button", { name: "Entrar com sua conta" }).click();
        await expect(sso.locator("#username")).toBeVisible();
        await sso.close();
        await page.reload();
        await expect(
          page.getByText("Sessão aberta por Operador QA"),
        ).toBeVisible();

        await checkIn(page, "Bianca");
        await checkIn(page, "Caio");
        const bianca = page.getByRole("listitem", { name: "Bianca" });
        await expect(nextSeller(page)).toContainText("Bianca");
        await holdForVideo(page);
        await bianca.getByRole("button", { name: "Pausar" }).click();
        await expect(nextSeller(page)).toContainText("Caio");
        await holdForVideo(page);
        await bianca.getByRole("button", { name: "Retomar" }).click();
        await expect(nextSeller(page)).toContainText("Bianca");
        await holdForVideo(page);
        await page
          .getByRole("button", { name: "Reserva", exact: true })
          .click();
        await expect(page.getByText("Alterações salvas")).toBeVisible();
        await expect(nextSeller(page)).toContainText("Bianca");
        await page.getByRole("button", { name: "Venda", exact: true }).click();
        await expect(nextSeller(page)).toContainText("Caio");
        await holdForVideo(page);
        const size = page.getByRole("button", {
          name: "Variante indisponível",
        });
        await size.click();
        const note = page.getByRole("textbox", { name: "Observação" });
        await expect(note).toBeFocused();
        await expect(note).toHaveAttribute("aria-invalid", "true");
        await expect(nextSeller(page)).toContainText("Caio");
        await note.fill("Modelo Azul · tamanho 38");
        await size.click();
        await expect(nextSeller(page)).toContainText("Bianca");
        await holdForVideo(page);
        await page
          .getByRole("button", { name: "Desfazer última ação" })
          .click();
        await page
          .getByRole("textbox", { name: "Motivo" })
          .fill("Registro duplicado");
        await page
          .getByRole("button", { name: "Desfazer ação", exact: true })
          .click();
        await expect(nextSeller(page)).toContainText("Caio");
        await page.getByRole("button", { name: "Preço", exact: true }).click();
        await expect(nextSeller(page)).toContainText("Bianca");
        await holdForVideo(page);
        await noOverflow(page);
        await page.setViewportSize({ width: 320, height: 568 });
        await noOverflow(page);
        await bianca.getByRole("button", { name: "Fazer check-out" }).click();
        await expect(nextSeller(page)).toContainText("Caio");
        await page.getByRole("button", { name: "Histórico do dia" }).click();
        const daily = page.getByRole("dialog", { name: "Histórico do dia" });
        await expect(
          daily.getByText("Check-out", { exact: true }),
        ).toBeVisible();
        await expect(
          daily.getByText("Ação desfeita", { exact: true }),
        ).toBeVisible();
        await expect(
          daily.getByText("Registro duplicado", { exact: true }),
        ).toHaveCount(0);
        await noOverflow(page);
        await daily.getByRole("button", { name: "Fechar diálogo" }).click();
        await holdForVideo(page);
        await page.getByRole("button", { name: "Encerrar sessão" }).click();
        await expect(
          page.getByRole("button", { name: "Entrar na loja" }),
        ).toBeVisible();
        await holdForVideo(page);
      } finally {
        await saveRecording(floor, page, testInfo, "03-operacao-da-loja");
      }
    });

    await test.step("The admin history contains each recorded action", async () => {
      // The admin's Keycloak SSO is independent of the terminal context.
      auditPage = await admin.newPage();
      watch(auditPage);
      await auditPage.goto("/?view=queue&store_id=queue-e2e");
      await auditPage
        .getByRole("button", { name: "Entrar com sua conta" })
        .click();
      await auditPage
        .getByRole("button", { name: "Lista da vez", exact: true })
        .click();
      const active = auditPage.getByRole("listitem", { name: "Caio" });
      await active.getByRole("button", { name: "Pausar" }).click();
      await expect(nextSeller(auditPage)).toHaveCount(0);
      await active.getByRole("button", { name: "Retomar" }).click();
      await expect(nextSeller(auditPage)).toContainText("Caio");
      await active.getByRole("button", { name: "Fazer check-out" }).click();
      await expect(auditPage.getByText("Fila vazia")).toBeVisible();
      const indicators = auditPage.getByRole("region", {
        name: "Indicadores da Lista da vez",
      });
      await expect(indicators.getByText(/66,7\s*%/)).toBeVisible();
      await expect(
        indicators.getByText("Preço", { exact: true }),
      ).toBeVisible();
      await expect(
        indicators.getByText("Variante indisponível", { exact: true }),
      ).toHaveCount(0);
      await noOverflow(auditPage);
      await auditPage.getByRole("tab", { name: "Histórico" }).click();
      for (const action of [
        "Sessão aberta",
        "Sessão encerrada",
        "Check-in",
        "Check-out",
        "Pausa",
        "Retorno da pausa",
        "Venda",
        "Preço",
        "Ação desfeita",
        "Configuração alterada",
      ]) {
        await expect(
          auditPage.getByText(action, { exact: true }).first(),
        ).toBeVisible();
      }
      await expect(
        auditPage.getByText("Operador QA · Tela da loja").first(),
      ).toBeVisible();
      await expect(
        auditPage.getByText("Registro duplicado", { exact: true }),
      ).toBeVisible();
      await expect(
        auditPage.getByText("Modelo Azul · tamanho 38", { exact: true }),
      ).toBeVisible();
      await auditPage
        .getByRole("heading", { name: "Histórico de ações" })
        .evaluate((heading) => heading.scrollIntoView({ block: "start" }));
      await holdForVideo(auditPage);
      await auditPage
        .getByText("Configuração alterada", { exact: true })
        .scrollIntoViewIfNeeded();
      await holdForVideo(auditPage);
      await auditPage.setViewportSize(mobile);
      await auditPage.goto("/gestao/customers?store_id=queue-e2e");
      const report = auditPage.getByRole("region", {
        name: "Indicadores da Lista da vez",
      });
      await expect(report.getByText(/66,7\s*%/)).toBeVisible();
      await expect(
        report.getByText("2 de 3 atendimentos com sucesso", { exact: true }),
      ).toBeVisible();
      await expect(report.getByText("Reserva", { exact: true })).toBeVisible();
      await noOverflow(auditPage);
      await holdForVideo(auditPage);
      expect(errors).toEqual([]);
    });
  } finally {
    await saveRecording(admin, auditPage, testInfo, "04-historico");
  }
});
