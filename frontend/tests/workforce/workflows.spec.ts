import { expect, test, type Locator, type Page } from "@playwright/test";
import { Temporal } from "@js-temporal/polyfill";

const ana = "Ana Silva";
const diego = "Diego Santos";
const storePath = (store: string) => "/api/v1/stores/" + store;
const workforce = (store: string) => storePath(store) + "/workforce";
const today = () => Temporal.Now.plainDateISO("America/Sao_Paulo");
const day = (days: number) => today().add({ days }).toString();

async function signIn(page: Page, user: "manager" | "ana" | "diego") {
  await page.waitForURL(/\/protocol\/openid-connect\/auth/, { timeout: 30_000 });
  await page.locator("#username").fill(user);
  await page.locator("#password").fill("workforce-test-only");
  await page.locator("#kc-login").click();
}

async function openShifts(page: Page, store: string, user: "manager" | "ana") {
  await page.goto("/");
  await page.getByRole("button", { name: "Entrar com sua conta" }).click();
  await signIn(page, user);
  await expect(
    page
      .getByRole("button", { name: /^Account menu,/ })
      .or(page.getByRole("button", { name: "Abrir menu", exact: true })),
  ).toBeVisible();
  await page.goto("/?view=shifts&store_id=" + store);
  await expect(
    page.getByRole("tab", { name: "Escala", exact: true }),
  ).toBeVisible();
}

async function select(
  scope: Page | Locator,
  label: string,
  name: string | RegExp,
) {
  await scope.getByRole("combobox", { name: label, exact: true }).click();
  // Select uses a portal, so options are looked up at the page level.
  const page = "page" in scope ? scope.page() : scope;
  await page
    .getByRole("option", { name, exact: typeof name === "string" })
    .click();
}

async function preset(page: Page, label: string) {
  await page.getByRole("button", { name: /^Período:/ }).click();
  await page.getByRole("button", { name: label, exact: true }).click();
  await page.getByRole("button", { name: "Aplicar", exact: true }).click();
}

function outcome(page: Page, method: string, path: string) {
  return page.waitForResponse(
    (response) =>
      response.request().method() === method &&
      new URL(response.url()).pathname === path,
  );
}

async function fillShift(page: Page, person: string, date: string) {
  await page.getByRole("button", { name: "Novo turno", exact: true }).click();
  const form = page.getByRole("dialog");
  await select(form, "Colaborador", person);
  await form.getByLabel("Início do turno").fill(date + "T09:00");
  await form.getByLabel("Fim do turno").fill(date + "T13:00");
  await form.getByLabel("Intervalo em minutos").fill("0");
  return form;
}

async function createShift(
  page: Page,
  person: string,
  date: string,
  publish = false,
) {
  const form = await fillShift(page, person, date);
  if (publish)
    await form
      .getByRole("checkbox", { name: "Publicar para a equipe" })
      .check();
  await form.getByRole("button", { name: "Salvar turno" }).click();
  await expect(form).toBeHidden();
}

test("manager saves special hours and previews a closure without changing coverage", async ({
  page,
}) => {
  await openShifts(page, "coverage", "manager");
  await page.getByRole("tab", { name: "Configuração" }).click();
  const date = day(1);
  await page.getByLabel("Data da exceção").fill(date);
  const special = page.locator("section").filter({
    has: page.getByRole("heading", { name: "Horários especiais" }),
  });
  await special.getByLabel("Abertura", { exact: true }).fill("10:00");
  await special.getByLabel("Fechamento", { exact: true }).fill("14:00");
  await special.getByLabel("Equipe mínima", { exact: true }).fill("2");
  const saved = outcome(page, "PUT", workforce("coverage") + "/configuration");
  await special.getByRole("button", { name: "Salvar exceção" }).click();
  expect((await saved).status()).toBe(200);
  await expect(special.getByLabel("Exceções cadastradas")).toContainText(
    "10:00–14:00",
  );

  await page.getByRole("tab", { name: "Escala", exact: true }).click();
  await preset(page, "Próximos 7 dias");
  const baseline = page.locator("section").filter({
    has: page.getByRole("heading", { name: "Cobertura prevista", exact: true }),
  });
  await expect(baseline).toContainText("8,0");
  await page.getByRole("button", { name: "Simular cenário" }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Data com horário simulado").fill(date);
  await dialog.getByRole("checkbox", { name: "Simular loja fechada" }).check();
  await dialog.getByRole("button", { name: "Calcular cenário" }).click();
  await expect(
    dialog.getByText(/Horas de equipe em falta.*8h 00min → 0h 00min/),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();
  await page.reload();
  await expect(baseline).toContainText("8,0");
  await expect(
    page.getByText("Nenhum turno no período", { exact: true }),
  ).toBeVisible();
});

test("publishing and swapping shifts updates each employee's own schedule", async ({
  page,
  browser,
}) => {
  await openShifts(page, "schedule", "manager");
  await preset(page, "Próximos 7 dias");
  await createShift(page, ana, day(1));
  await createShift(page, diego, day(2), true);
  const table = page.getByRole("table", { name: "Turnos planejados" });
  const draft = table.getByRole("row").filter({ hasText: ana });
  await expect(draft).toContainText("Rascunho");

  const employee = await browser.newContext({
    baseURL: process.env.WORKFORCE_TEST_URL,
    timezoneId: "America/Sao_Paulo",
    reducedMotion: "reduce",
  });
  try {
    const personal = await employee.newPage();
    await openShifts(personal, "schedule", "ana");
    await preset(personal, "Próximos 7 dias");
    await expect(
      personal.getByText("Nenhum turno no período", { exact: true }),
    ).toBeVisible();
    await expect(
      personal.getByRole("button", { name: "Novo turno" }),
    ).toBeHidden();
    await expect(
      personal.getByRole("tab", { name: "Configuração" }),
    ).toBeHidden();

    await draft.getByRole("button", { name: "Publicar", exact: true }).click();
    await expect(draft).toContainText("Publicado");
    await personal.reload();
    await preset(personal, "Próximos 7 dias");
    const personalTable = personal.getByRole("table", {
      name: "Turnos planejados",
    });
    const dateText = (offset: number) =>
      new Intl.DateTimeFormat("pt-BR", {
        day: "2-digit",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
        timeZone: "America/Sao_Paulo",
      }).format(new Date(day(offset) + "T09:00-03:00"));
    await expect(
      personalTable.getByRole("row").filter({ hasText: ana }),
    ).toContainText(dateText(1));
    await expect(
      personalTable.getByRole("row").filter({ hasText: diego }),
    ).toHaveCount(0);

    await page.getByRole("button", { name: "Trocar turnos" }).click();
    const dialog = page.getByRole("dialog");
    await select(dialog, "Primeiro turno", /^Ana Silva/);
    await select(dialog, "Segundo turno", /^Diego Santos/);
    await dialog
      .getByLabel("Motivo da troca")
      .fill("Troca combinada entre os dois colaboradores");
    await dialog.getByRole("button", { name: "Confirmar troca" }).click();
    await expect(dialog).toBeHidden();
    await expect(table.getByRole("row").filter({ hasText: ana })).toContainText(
      dateText(2),
    );
    await expect(
      table.getByRole("row").filter({ hasText: diego }),
    ).toContainText(dateText(1));
    await personal.reload();
    await preset(personal, "Próximos 7 dias");
    await expect(
      personalTable.getByRole("row").filter({ hasText: ana }),
    ).toContainText(dateText(2));
    await expect(
      personalTable.getByRole("row").filter({ hasText: diego }),
    ).toHaveCount(0);
  } finally {
    await employee.close();
  }
});

test("approved vacation blocks scheduling until the absence is canceled", async ({
  page,
}) => {
  await openShifts(page, "absence", "manager");
  await preset(page, "Próximos 7 dias");
  await page.getByRole("button", { name: "Registrar ausência" }).click();
  const dialog = page.getByRole("dialog");
  await select(dialog, "Colaborador", ana);
  await select(dialog, "Tipo de ausência", "Férias");
  const date = day(1);
  await dialog.getByLabel("Primeiro dia").fill(date);
  await dialog.getByLabel("Último dia").fill(date);
  await dialog.getByRole("button", { name: "Salvar ausência" }).click();
  await expect(dialog).toBeHidden();
  const vacation = page.getByRole("row").filter({ hasText: "Férias" });
  await expect(vacation).toContainText(ana);

  const form = await fillShift(page, ana, date);
  const rejected = outcome(page, "POST", storePath("absence") + "/shifts");
  await form.getByRole("button", { name: "Salvar turno" }).click();
  expect((await rejected).status()).toBe(409);
  await expect(
    form.getByText("Colaborador indisponível no período"),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await vacation.getByRole("button", { name: "Cancelar ausência" }).click();
  await expect(vacation).toHaveCount(0);
  await createShift(page, ana, date);
  await expect(
    page.getByRole("row").filter({ hasText: "Rascunho" }),
  ).toContainText(ana);
});

test("end of employment blocks future shifts and a new employment period restores eligibility", async ({
  page,
}) => {
  await openShifts(page, "employment", "manager");
  await page.getByRole("tab", { name: "Configuração" }).click();
  await select(page, "Colaborador", diego);
  await page.getByRole("button", { name: "Adicionar vínculo" }).click();
  await page.getByLabel("Admissão no vínculo 1").fill(day(-7));
  await page.getByLabel("Último dia no vínculo 1").fill(day(0));
  const ended = outcome(
    page,
    "PUT",
    workforce("employment") + "/people/00000000-0000-0000-0000-000000000003",
  );
  await page.getByRole("button", { name: "Salvar vínculo" }).click();
  expect((await ended).status()).toBe(200);
  await expect(
    page.getByText("Alterações salvas", { exact: true }),
  ).toBeVisible();
  await page.getByRole("tab", { name: "Escala", exact: true }).click();
  await preset(page, "Próximos 7 dias");
  const date = day(1);
  const form = await fillShift(page, diego, date);
  const rejected = outcome(page, "POST", storePath("employment") + "/shifts");
  await form.getByRole("button", { name: "Salvar turno" }).click();
  expect((await rejected).status()).toBe(409);
  await expect(
    form.getByText("Turno fora do período de vínculo na loja"),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByRole("tab", { name: "Configuração" }).click();
  await select(page, "Colaborador", diego);
  await page.getByRole("button", { name: "Adicionar vínculo" }).click();
  await page.getByLabel("Admissão no vínculo 2").fill(date);
  const saved = page.waitForResponse(
    (response) =>
      response.request().method() === "PUT" &&
      new URL(response.url()).pathname.startsWith(
        workforce("employment") + "/people/",
      ),
  );
  await page.getByRole("button", { name: "Salvar vínculo" }).click();
  expect((await saved).status()).toBe(200);
  await expect(
    page.getByRole("button", { name: "Adicionar vínculo" }),
  ).toBeDisabled();
  await page.getByRole("tab", { name: "Escala", exact: true }).click();
  await createShift(page, diego, date);
  await expect(
    page.getByRole("row").filter({ hasText: "Rascunho" }),
  ).toContainText(diego);
});

async function openKiosk(page: Page, user: "ana" | "diego") {
  await page.getByRole("button", { name: "Identificar-me" }).click();
  await signIn(page, user);
  await expect(
    page.getByRole("heading", { name: "Loja Presença" }),
  ).toBeVisible();
}

test.describe("shared mobile kiosk", () => {
  test.use({
    viewport: { width: 390, height: 844 },
    isMobile: true,
    hasTouch: true,
  });

  test("two employees share a terminal and manager treatment preserves original marks", async ({
    page,
    browser,
  }) => {
    await page.goto("/registro/attendance");
    await expect(
      page.getByRole("button", { name: "Entrada", exact: true }),
    ).toBeHidden();
    await openKiosk(page, "ana");
    await expect(page.getByText(ana, { exact: true })).toBeVisible();

    const path = workforce("attendance") + "/marks";
    const recorded = outcome(page, "POST", path);
    // A personal mark outside the expected sequence is recorded for review.
    await page.getByRole("button", { name: "Saída", exact: true }).click();
    const response = await recorded;
    expect(response.status()).toBe(201);
    const original = await response.json();
    await expect(
      page.getByText("Presença registrada", { exact: true }),
    ).toBeVisible();
    const requestHeaders = response.request().headers();
    const headers = {
      Authorization: requestHeaders.authorization,
      "Idempotency-Key": requestHeaders["idempotency-key"],
    };
    const replay = await page.request.post(path, {
      headers,
      data: { action: "end", channel: "kiosk" },
    });
    expect(replay.status()).toBe(201);
    expect(await replay.json()).toEqual(original);
    const mismatch = await page.request.post(path, {
      headers,
      data: { action: "start", channel: "kiosk" },
    });
    expect(mismatch.status()).toBe(409);

    const logout = page.waitForResponse((result) =>
      new URL(result.url()).pathname.endsWith(
        "/protocol/openid-connect/logout",
      ),
    );
    await page
      .getByRole("button", { name: "Finalizar e liberar terminal" })
      .click();
    expect((await logout).status()).toBeLessThan(400);
    await expect(page).toHaveURL(/\/registro\/attendance$/);
    await expect(
      page.getByRole("button", { name: "Identificar-me" }),
    ).toBeVisible();
    await expect(page.getByText(ana, { exact: true })).toBeHidden();
    await openKiosk(page, "diego");
    await expect(page.getByText(diego, { exact: true })).toBeVisible();
    await expect(page.getByText(/Última marcação/)).toBeHidden();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(390);
    const nextMark = outcome(page, "POST", path);
    await page.getByRole("button", { name: "Entrada", exact: true }).click();
    const nextResponse = await nextMark;
    expect(nextResponse.status()).toBe(201);
    const secondMark = await nextResponse.json();
    expect(secondMark.subject).not.toBe(original.subject);
    await expect(
      page.getByText("Presença registrada", { exact: true }),
    ).toBeVisible();
    const dayOfMark = Temporal.Instant.from(secondMark.at)
      .toZonedDateTimeISO("America/Sao_Paulo")
      .toPlainDate()
      .toString();
    const personal = await page.request.get(
      workforce("attendance") +
        "/measurements?start=" +
        dayOfMark +
        "&end=" +
        dayOfMark,
      {
        headers: {
          Authorization: nextResponse.request().headers().authorization,
        },
      },
    );
    expect(personal.status()).toBe(200);
    expect((await personal.json()).original_marks).toEqual([secondMark]);

    const manager = await browser.newContext({
      baseURL: process.env.WORKFORCE_TEST_URL,
      timezoneId: "America/Sao_Paulo",
      reducedMotion: "reduce",
    });
    try {
      const admin = await manager.newPage();
      await openShifts(admin, "attendance", "manager");
      await admin.getByRole("tab", { name: "Apuração" }).click();
      const originals = admin.getByRole("table", {
        name: "Marcações originais",
      });
      const anaMark = originals.getByRole("row").filter({ hasText: ana });
      await expect(anaMark).toContainText("Saída");
      const hours = admin.getByRole("table", {
        name: "Jornada por colaborador",
      });
      const anaHours = hours.getByRole("row").filter({ hasText: ana });
      await expect(anaHours.getByRole("cell").last()).toHaveText("1");
      await expect(
        originals.getByRole("row").filter({ hasText: diego }),
      ).toContainText("Entrada");
      await anaMark.getByRole("button", { name: "Ajustar" }).click();
      const dialog = admin.getByRole("dialog");
      await select(dialog, "Tipo de ajuste", "Desconsiderar marcação");
      const reason = "Marcação isolada revisada com a colaboradora";
      await dialog.getByLabel("Motivo do ajuste").fill(reason);
      const adjustment = outcome(
        admin,
        "POST",
        workforce("attendance") + "/adjustments",
      );
      await dialog.getByRole("button", { name: "Registrar ajuste" }).click();
      expect((await adjustment).status()).toBe(201);
      await expect(dialog).toBeHidden();
      const history = admin.getByRole("table", {
        name: "Histórico de ajustes",
      });
      await expect(
        history.getByRole("row").filter({ hasText: ana }),
      ).toContainText(reason);
      await expect(anaMark).toContainText("Saída");
      await expect(anaMark).toHaveCount(1);
      await expect(anaHours).toHaveCount(0);
      await admin.reload();
      await admin.getByRole("tab", { name: "Apuração" }).click();
      await expect(history.getByText(reason, { exact: true })).toBeVisible();
      await expect(anaMark).toContainText("Saída");
    } finally {
      await manager.close();
    }
  });
});

test("the API enforces personal access, store membership and the shifts entitlement", async ({
  page,
}) => {
  const unauthenticated = await page.request.get(
    workforce("restricted") + "/station",
  );
  expect(unauthenticated.status()).toBe(401);

  await page.goto("/registro/restricted");
  await page.getByRole("button", { name: "Identificar-me" }).click();
  const station = outcome(page, "GET", workforce("restricted") + "/station");
  await signIn(page, "ana");
  const rejected = await station;
  expect(rejected.status()).toBe(403);
  await expect(
    page.getByRole("alert").filter({ hasText: "Sem permissão para esta ação" }),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Entrada", exact: true }),
  ).toBeHidden();

  const headers = { Authorization: rejected.request().headers().authorization };
  const otherTenant = await page.request.post(
    workforce("external") + "/marks",
    {
      headers: { ...headers, "Idempotency-Key": "outside-tenant-test" },
      data: { action: "start", channel: "kiosk" },
    },
  );
  expect(otherTenant.status()).toBe(403);
  const disabled = await page.request.get(workforce("disabled") + "/station", {
    headers,
  });
  expect(disabled.status()).toBe(403);
  expect((await disabled.json()).detail).toBe("Módulo de escalas indisponível");
  const forbidden = await page.request.get(
    workforce("absence") + "/configuration",
    { headers },
  );
  expect(forbidden.status()).toBe(403);
  const adjust = await page.request.post(
    workforce("absence") + "/adjustments",
    {
      headers: { ...headers, "Idempotency-Key": "unauthorized-test" },
      data: {
        operation: "add",
        subject: "00000000-0000-0000-0000-000000000002",
        action: "start",
        at: new Date().toISOString(),
        reason: "Teste de acesso",
      },
    },
  );
  expect(adjust.status()).toBe(403);
});

test("a paired tablet accepts only the current personal PIN and clears the identity after a mark", async ({
  page,
  browser,
}) => {
  const staff = await browser.newContext({
    baseURL: process.env.WORKFORCE_TEST_URL,
  });
  try {
    const account = await staff.newPage();
    await openShifts(account, "collector", "ana");
    await account.getByRole("tab", { name: "Terminal", exact: true }).click();
    await account
      .getByRole("button", { name: "Gerar PIN", exact: true })
      .click();
    const revealed = account
      .getByRole("status")
      .filter({ hasText: "Seu novo PIN" });
    const digits = revealed.getByText(/^\d{6}$/, { exact: true });
    await expect(digits).toBeVisible();
    const originalPin = (await digits.textContent())!;
    await revealed.getByRole("button", { name: "Ocultar PIN" }).click();
    await expect(digits).toBeHidden();
    await expect(
      account.getByRole("button", { name: "Habilitar neste dispositivo" }),
    ).toBeHidden();

    await page.setViewportSize({ width: 390, height: 844 });
    await openShifts(page, "collector", "manager");
    await page.getByRole("tab", { name: "Terminal", exact: true }).click();
    await page.getByLabel("Nome do dispositivo").fill("Tablet do caixa");
    await page
      .getByRole("button", { name: "Habilitar neste dispositivo" })
      .click();
    await expect(page).toHaveURL(/\/registro\/collector$/);
    const employee = page.getByRole("button", { name: ana, exact: true });
    await expect(employee).toBeVisible();
    await expect(page.locator("time")).toHaveText(/^\d{2}:\d{2}:\d{2}$/);

    const submit = page.getByRole("button", { name: "Registrar ponto" });
    const markPath = workforce("collector") + "/kiosk/punch";
    await employee.click();
    await page.getByLabel("PIN pessoal").fill(originalPin);
    const first = outcome(page, "POST", markPath);
    await submit.click();
    expect((await first).status()).toBe(201);
    await expect(
      page.getByText("Presença registrada", { exact: true }),
    ).toBeVisible();
    await expect(employee).toBeVisible({ timeout: 8_000 });
    await expect(page.getByLabel("PIN pessoal")).toBeHidden();

    const changed = originalPin === "749206" ? "194836" : "749206";
    await account.getByLabel("Novo PIN").fill(changed);
    await account
      .getByRole("button", { name: "Alterar PIN", exact: true })
      .click();
    await expect(
      account.getByText("PIN atualizado", { exact: true }),
    ).toBeVisible();

    await employee.click();
    await page.getByLabel("PIN pessoal").fill(originalPin);
    const denied = outcome(page, "POST", markPath);
    await submit.click();
    expect((await denied).status()).toBe(401);
    await expect(
      page.getByRole("alert").filter({ hasText: "PIN inválido" }),
    ).toBeVisible();
    await page.getByLabel("PIN pessoal").fill(changed);
    const second = outcome(page, "POST", markPath);
    await submit.click();
    const response = await second;
    expect(response.status()).toBe(201);
    expect((await response.json()).action).toBe("punch");
    await expect(
      page.getByText("Presença registrada", { exact: true }),
    ).toBeVisible();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBeLessThanOrEqual(390);
  } finally {
    await staff.close();
  }
});

test("an enrolled terminal runs Lista da vez beside attendance when the store blends them", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await openShifts(page, "blended", "manager");
  await page.getByRole("tab", { name: "Terminal", exact: true }).click();
  await expect(
    page.getByRole("switch", { name: "Terminal habilitado" }),
  ).toBeChecked();
  await page.getByLabel("Nome do dispositivo").fill("Tablet da loja");
  await page
    .getByRole("button", { name: "Habilitar neste dispositivo" })
    .click();
  await expect(page).toHaveURL(/\/registro\/blended$/);
  await expect(
    page.getByRole("heading", { name: "Terminal da loja", level: 1 }),
  ).toBeVisible();

  await select(page, "Vendedor para check-in", ana);
  const command = outcome(page, "POST", workforce("blended") + "/kiosk/queue");
  await page.getByRole("button", { name: "Fazer check-in" }).click();
  expect((await command).status()).toBe(200);
  await expect(page.getByRole("listitem", { name: ana })).toBeVisible();
  const reason = outcome(page, "POST", workforce("blended") + "/kiosk/queue");
  await page
    .getByRole("textbox", { name: "Observação" })
    .fill("Observação de teste");
  await page.getByRole("button", { name: "Preço", exact: true }).click();
  expect((await reason).status()).toBe(200);
  await expect(page.getByRole("dialog")).toBeHidden();
  await expect(
    page.getByRole("button", { name: "Desfazer última ação" }),
  ).toBeVisible();
  const openHistory = page.getByRole("button", { name: "Histórico do dia" });
  await openHistory.click();
  const history = page.getByRole("dialog", { name: "Histórico do dia" });
  const result = history.getByRole("listitem").filter({ hasText: "Preço" });
  await expect(result).toContainText(ana);
  await expect(result).toContainText("Tablet da loja · Terminal de presença");
  await expect(history.getByText("Check-in", { exact: true })).toBeVisible();
  await expect(
    history.getByText("Observação de teste", { exact: true }),
  ).toHaveCount(0);
  await expect(result.locator("time")).toHaveAttribute(
    "datetime",
    /^\d{4}-\d{2}-\d{2}T/,
  );
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth),
  ).toBeLessThanOrEqual(390);
  await page.setViewportSize({ width: 1280, height: 800 });
  await expect(result).toBeVisible();
  await history.getByRole("button", { name: "Fechar diálogo" }).click();
  await expect(openHistory).toBeFocused();

  await page.getByRole("tab", { name: "Presença", exact: true }).click();
  await expect(
    page.getByRole("button", { name: ana, exact: true }),
  ).toBeVisible();
});
