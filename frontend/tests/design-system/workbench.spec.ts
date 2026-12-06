import { expect, test, type Page } from "@playwright/test";
const choose = async (page: Page, label: string, option: string) => {
  await page.getByRole("combobox", { name: label }).click();
  await page.getByRole("option", { name: option, exact: true }).click();
};
const preset = async (page: Page, option: string) => {
  await page.getByRole("button", { name: /^Período:/ }).click();
  await page.getByRole("dialog", { name: "Período", exact: true }).waitFor();
  await page.getByRole("button", { name: option, exact: true }).click();
  await page.getByRole("button", { name: "Aplicar", exact: true }).click();
  await expect(
    page.getByRole("dialog", { name: "Período", exact: true }),
  ).toHaveCount(0);
};

test("nested workspace, breadcrumb, clear KPI tabs, role defaults and hover/help", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("console", (message) => {
    if (message.type() === "error" && message.text().includes("hydrated"))
      errors.push(message.text());
  });
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.goto("/design-system");
  await page.evaluate(() => document.fonts.ready);
  await expect(
    page.getByRole("navigation", { name: "Localização" }),
  ).toContainText("Loja 01");
  const sales = page.getByRole("tab", { name: /^Vendas/ });
  await expect(sales).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("tab")).toHaveCount(3);
  expect((await sales.boundingBox())!.y).toBeLessThan(130);
  expect(
    (await page
      .getByRole("slider", { name: /^Vendas acumuladas em 18\/11/ })
      .boundingBox())!.y,
  ).toBeLessThan(440);
  await expect(page.getByRole("tab", { name: /^Estoques/ })).toContainText(
    "33,2%",
  );
  await expect(page.getByRole("tab", { name: /^Estoques/ })).toContainText(
    "Risco",
  );
  const help = page.getByRole("button", {
    name: "Sobre Vendas acumuladas no dia",
    exact: true,
  });
  await help.hover();
  await expect(page.getByRole("tooltip")).toContainText(
    "Acumulado de vendas válidas",
  );
  await help.click();
  await expect(page.getByRole("dialog")).toContainText("troca externa");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await sales.click();
  expect(
    await sales.evaluate((node) => getComputedStyle(node).outlineWidth),
  ).toBe("0px");
  await page.keyboard.press("ArrowRight");
  await expect(page.getByRole("tab", { name: /^Estoques/ })).toBeFocused();
  await expect(
    page.getByRole("heading", {
      name: "Saúde do estoque no período",
      exact: true,
    }),
  ).toBeVisible();
  await expect(
    page.getByRole("columnheader", { name: "Valor referencial" }),
  ).toHaveCount(0);
  await choose(page, "Perfil de referência", "Proprietário");
  await expect(page.getByRole("tab")).toHaveCount(5);
  await expect(page.getByRole("tab", { name: /^Financeiro/ })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await expect(
    page.getByRole("heading", { name: "Exposição de caixa", exact: true }),
  ).toBeVisible();
  await expect(page.getByRole("button", { name: /^Período:/ })).toContainText(
    "25",
  );
  await preset(page, "Este mês");
  await expect(
    page.getByRole("heading", {
      name: "Saldo escriturado do banco",
      exact: true,
    }),
  ).toBeVisible();
  await expect(
    page.getByRole("region", {
      name: "Saldo escriturado do banco",
      exact: true,
    }),
  ).toContainText("30.982,07");
  await page.getByRole("button", { name: "Recolher menu" }).click();
  await expect(
    page.getByRole("button", { name: "Expandir menu" }),
  ).toBeVisible();
  expect(errors).toEqual([]);
});

test("presets and custom range filter only the selected pane and persist by topic", async ({
  page,
}) => {
  await page.goto("/design-system");
  const sales = page.getByRole("tab", { name: /^Vendas/ });
  const headline = await sales.innerText();
  await preset(page, "Mês passado");
  await expect(page.getByRole("button", { name: /^Período:/ })).toContainText(
    "out.",
  );
  expect(await sales.innerText()).toBe(headline);
  await page.getByRole("tab", { name: /^Relacionamento/ }).click();
  await expect(page.getByRole("button", { name: /^Período:/ })).toContainText(
    "nov.",
  );
  await preset(page, "Esta semana");
  await page.getByRole("tab", { name: /^Vendas/ }).click();
  await expect(page.getByRole("button", { name: /^Período:/ })).toContainText(
    "out.",
  );
  await page.reload();
  await expect(page.getByRole("button", { name: /^Período:/ })).toContainText(
    "out.",
  );
  await preset(page, "Este mês");
  await page.getByRole("button", { name: /^Período:/ }).click();
  await page
    .getByRole("button", { name: /quarta-feira, 4 de novembro de 2026/ })
    .click();
  await page
    .getByRole("button", { name: /quinta-feira, 12 de novembro de 2026/ })
    .click();
  await page.getByRole("button", { name: "Aplicar", exact: true }).click();
  const name = await page
    .getByRole("button", { name: /^Período:/ })
    .getAttribute("aria-label");
  expect(name).toMatch(/4.*12.*nov/);
  expect(await sales.innerText()).toBe(headline);
  await page.reload();
  await expect(page.getByRole("button", { name: /^Período:/ })).toHaveAttribute(
    "aria-label",
    name!,
  );
  const stored = await page.evaluate(() => Object.entries(localStorage));
  expect(
    stored.some(
      ([key, value]) =>
        key.endsWith("sales:date-range") &&
        JSON.parse(value).start === "2026-11-04",
    ),
  ).toBe(true);
  await page.evaluate(() =>
    localStorage.setItem(
      "fq:ui:v2:workbench/store-01/sales:date-range",
      JSON.stringify({ start: "2026-02-30", end: "2026-03-01" }),
    ),
  );
  await page.reload();
  await expect(page.getByRole("button", { name: /^Período:/ })).toContainText(
    "18",
  );
});

test("mobile date picker, navigation, search, semantic empty state and recovery", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/design-system");
  await expect(page.getByRole("button", { name: /^Vendas/ })).toBeVisible();
  await expect(page.getByRole("button", { name: /^Estoques/ })).toBeVisible();
  await expect(
    page.getByRole("button", { name: /^Relacionamento/ }),
  ).toBeVisible();
  await expect(page.getByRole("tab")).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^Período:/ })).toHaveCount(0);
  await expect(
    page.getByRole("heading", {
      name: "Vendas acumuladas no dia",
      exact: true,
    }),
  ).toHaveCount(0);
  await page.getByRole("button", { name: /^Vendas/ }).click();
  await expect(
    page.getByRole("button", { name: "Voltar aos indicadores" }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", {
      name: "Vendas acumuladas no dia",
      exact: true,
    }),
  ).toBeVisible();
  const filterButton = page.getByRole("button", { name: /^Filtros de Vendas/ });
  const backBox = await page
    .getByRole("button", { name: "Voltar aos indicadores" })
    .boundingBox();
  const filterBox = await filterButton.boundingBox();
  expect(Math.abs(backBox!.y - filterBox!.y)).toBeLessThan(8);
  await filterButton.click();
  const sheet = page.getByRole("dialog", {
    name: "Filtros de Vendas",
    exact: true,
  });
  await expect(sheet).toBeVisible();
  await sheet.getByRole("button", { name: /^Período:/ }).click();
  const calendar = page.getByRole("dialog", { name: "Período", exact: true });
  await expect(calendar).toBeVisible();
  const box = (await calendar.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(390);
  expect(box.y).toBeGreaterThanOrEqual(0);
  expect(box.y + box.height).toBeLessThanOrEqual(844);
  await calendar
    .getByRole("button", { name: "Mês passado", exact: true })
    .click();
  await calendar.getByRole("button", { name: "Aplicar", exact: true }).click();
  await expect(sheet.getByRole("button", { name: /^Período:/ })).toContainText(
    "out.",
  );
  await sheet.getByRole("button", { name: "Concluir", exact: true }).click();
  await expect(sheet).toHaveCount(0);
  await expect(filterButton).toContainText("01/10–31/10");
  await page.getByRole("button", { name: "Voltar aos indicadores" }).click();
  await expect(page.getByRole("button", { name: /^Vendas/ })).toBeFocused();
  await page.getByRole("button", { name: /^Vendas/ }).click();
  await expect(filterButton).toContainText("01/10–31/10");
  await page.getByRole("button", { name: "Voltar aos indicadores" }).click();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    390,
  );
  await choose(page, "Perfil de referência", "Proprietário");
  const overview = page.getByRole("group", {
    name: "Indicadores",
    exact: true,
  });
  await expect(overview.getByRole("button")).toHaveCount(5);
  await overview.getByRole("button", { name: /^Financeiro/ }).click();
  await expect(
    page.getByRole("heading", { name: "Exposição de caixa", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", {
      name: "Vendas acumuladas no dia",
      exact: true,
    }),
  ).toHaveCount(0);
  await page.getByRole("button", { name: "Voltar aos indicadores" }).click();
  await expect(
    overview.getByRole("button", { name: /^Financeiro/ }),
  ).toBeFocused();
  await choose(page, "Perfil de referência", "Gerente");
  await expect(overview.getByRole("button")).toHaveCount(3);
  await expect(
    overview.getByRole("button", { name: /^Financeiro/ }),
  ).toHaveCount(0);
  await page.getByRole("button", { name: "Abrir menu" }).click();
  await page.getByRole("button", { name: "Clientes", exact: true }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await page
    .getByRole("searchbox", { name: "Buscar cliente" })
    .fill("does-not-exist");
  await expect(
    page.getByText("Nenhum cliente encontrado", { exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Limpar busca" }).click();
  await expect(
    page.getByText("Nenhum cliente encontrado", { exact: true }),
  ).toHaveCount(0);
  await page.getByRole("button", { name: "Abrir menu" }).click();
  await page
    .getByRole("button", { name: "Sistema visual", exact: true })
    .click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await choose(page, "Estado de referência", "Sem resultados");
  await expect(
    page.getByRole("heading", { name: "Nenhum resultado", exact: true }),
  ).toBeVisible();
  await choose(page, "Estado de referência", "Erro recuperável");
  await page.getByRole("button", { name: "Tentar novamente" }).click();
  await page
    .getByRole("textbox", { name: "Nome da visão · exemplo" })
    .fill("Resumo da semana");
  await page.getByRole("button", { name: "Salvar", exact: true }).click();
  await expect(
    page.getByText("Salvo neste exemplo.", { exact: true }),
  ).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    390,
  );
});

test("denied storage leaves the date range usable", async ({ page }) => {
  await page.addInitScript(() =>
    Object.defineProperty(window, "localStorage", {
      get: () => {
        throw Error("Denied");
      },
    }),
  );
  await page.goto("/design-system");
  await preset(page, "Mês passado");
  await expect(page.getByRole("button", { name: /^Período:/ })).toContainText(
    "out.",
  );
});
