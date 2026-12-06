import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";
import { apiStatus, chooseStore, openPurchases, signIn } from "../receiving/purchase-flow";

test("forecasts, adjusts, saves and exports a seasonal draft", async ({
  page,
}) => {
  await page.goto("/");
  await signIn(page, "compras");
  await chooseStore(page, "Compras QA", "compras-e2e");
  const purchases = await openPurchases(page);
  await expect(purchases.getByRole("link", { name: "Conferência de compras" })).toBeVisible();
  await purchases.getByRole("link", { name: "Compras sazonais" }).click();

  await page.getByLabel("Coleção planejada").fill("MI26");
  await page.getByLabel("Coleção comparável").fill("MI25");
  await expect(page.getByLabel("Primeiro mês de vendas")).toHaveValue(
    "2026-09",
  );
  await page.getByRole("button", { name: "Calcular cenário" }).click();
  await expect(
    page.getByRole("region", { name: "Demanda prevista" }),
  ).toContainText("20");
  await expect(
    page.getByRole("region", { name: "Vendas líquidas previstas" }),
  ).toContainText("1.600,00");
  await expect(
    page.getByRole("region", { name: "Vendas por mês de calendário" }),
  ).toContainText("08/2025");

  await page.getByRole("tab", { name: "Planejamento" }).click();
  await expect(
    page.getByRole("region", { name: "Consumo até a temporada" }),
  ).toContainText("08/2026");
  await expect(
    page.getByRole("region", { name: "Saldo reaproveitado" }),
  ).toContainText("3");

  await page.getByRole("tab", { name: "Seleção" }).click();
  await page.getByRole("textbox", { name: "SKU candidato" }).fill("00026");
  await page.getByRole("spinbutton", { name: "Custo cotado (R$)" }).fill("35");
  await page.getByRole("button", { name: "Incluir produto" }).click();
  await page.getByRole("button", { name: "Distribuir unidades" }).click();
  const quantity = page.getByRole("spinbutton", { name: "Unidades de 00026" });
  await expect(quantity).toHaveValue("20");
  await quantity.fill("4");
  await page.getByRole("tab", { name: "Pedido" }).click();
  await page
    .getByRole("textbox", { name: "Nome do rascunho" })
    .fill("Inverno QA");
  await page.getByRole("button", { name: "Salvar rascunho" }).click();
  await expect(
    page.getByRole("heading", { name: "Pedido salvo" }),
  ).toBeVisible();
  await page.reload();
  await page.getByRole("tab", { name: "Pedido" }).click();
  await page.getByRole("button", { name: "Inverno QA" }).click();
  await expect(
    page.getByRole("region", { name: "Pedido salvo" }),
  ).toContainText("140,00");
  const captured = page.waitForEvent("download");
  await page.getByRole("button", { name: "Baixar pedido CSV" }).click();
  const download = await captured;
  expect(await readFile(await download.path(), "utf8")).toBe(
    "Produto;Quantidade;Unidade\r\n00026;4;PC\r\n",
  );

  await page.setViewportSize({ width: 390, height: 844 });
  await expect(
    page.getByRole("heading", { name: "Pedido salvo" }),
  ).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    390,
  );
  expect(
    await page
      .locator('[role="tabpanel"][hidden]')
      .evaluateAll((panels) =>
        panels.every((panel) => panel.getBoundingClientRect().height === 0),
      ),
  ).toBe(true);
  await page.getByRole("tab", { name: "Pedido" }).focus();
  await page.keyboard.press("Home");
  await expect(
    page.getByRole("region", { name: "Demanda prevista" }),
  ).toContainText("20");
  await expect(page.getByText(/Inverno QA ·/)).toBeVisible();

  // This branch shares the tenant and catalog, but belongs to a different store scope.
  await page.goto("/?view=seasonal&store_id=compras-filial-e2e");
  await expect(page.getByText("Loja indisponível para sua conta")).toBeVisible();
  await expect(page.getByLabel("Coleção planejada")).toHaveCount(0);
  expect(await apiStatus(page, "/stores/compras-filial-e2e/seasonal/sources")).toBe(403);
  expect(await apiStatus(page, "/stores/compras-filial-e2e/receiving/orders")).toBe(403);
});
