import { expect, test } from "@playwright/test";
import { apiStatus, chooseStore, openMenu, openPurchases, signIn } from "./purchase-flow";

const receiving = "Conferência de compras";
const seasonal = "Compras sazonais";

test("owner follows both purchase destinations and restores store through history", async ({ page }) => {
  await page.goto("/");
  await signIn(page, "owner");
  await chooseStore(page, "Compras QA", "compras-e2e");
  const purchases = await openPurchases(page);
  const purchaseHome = "/?view=purchases&store_id=compras-e2e";
  const receivingPage = "/?view=receiving&store_id=compras-e2e";
  await expect(page).toHaveURL(purchaseHome);
  await purchases.getByRole("link", { name: receiving }).click();
  await expect(page).toHaveURL(receivingPage);
  await expect(page.getByRole("heading", { name: "Pedidos em conferência" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Nova conferência" })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("heading", { name: receiving, exact: true })).toBeVisible();
  await page.goBack();
  await expect(page).toHaveURL(purchaseHome);
  await expect(purchases.getByRole("link", { name: receiving })).toBeVisible();
  await page.goForward();
  await expect(page).toHaveURL(receivingPage);
  await expect(page.getByRole("heading", { name: receiving, exact: true })).toBeVisible();
  await page.getByRole("navigation", { name: "Localização" })
    .getByRole("button", { name: "Compras", exact: true }).click();
  await purchases.getByRole("link", { name: seasonal }).click();
  await expect(page.getByLabel("Coleção planejada")).toBeVisible();

  await chooseStore(page, "Filial Compras QA", "compras-filial-e2e");
  await expect(page.getByText("Loja sem origem de vendas")).toBeVisible();
  await expect(page.getByLabel("Coleção planejada")).toHaveCount(0);
  await page.goBack();
  await expect(page.getByLabel("Coleção planejada")).toBeVisible();

  await chooseStore(page, "Loja sem Catálogo", "compras-sem-catalogo-e2e");
  await expect(page.getByText("O Catálogo está desativado nesta loja.")).toBeVisible();
  await openPurchases(page);
  await expect(purchases).toHaveCount(0);
  await expect(page.getByText("O Catálogo está desativado nesta loja.")).toBeVisible();
  expect(await apiStatus(page, "/stores/compras-sem-catalogo-e2e/seasonal/sources")).toBe(403);
  expect(await apiStatus(page, "/stores/compras-sem-catalogo-e2e/receiving/orders")).toBe(403);
  await page.getByRole("button", { name: "Recolher menu" }).click();
  await expect((await openMenu(page)).getByRole("button", { name: "Compras", exact: true })).toBeVisible();
});

test("selected store survives normal sign-in and a purchase bookmark returns to its store", async ({ page }) => {
  const signOut = async () => {
    await page.getByRole("button", { name: /^Account menu,/ }).click();
    await page.getByRole("menuitem", { name: "Sair da conta" }).click();
    await expect(page.getByRole("button", { name: "Entrar com sua conta" })).toBeVisible();
  };

  await page.goto("/");
  await signIn(page, "owner");
  await chooseStore(page, "Filial Compras QA", "compras-filial-e2e");
  const purchases = await openPurchases(page);
  const bookmark = await purchases.getByRole("link", { name: receiving }).getAttribute("href");
  expect(bookmark).toBe("/?view=receiving&store_id=compras-filial-e2e");
  await signOut();
  await signIn(page, "owner");
  await expect(page.getByRole("combobox", { name: "Loja", exact: true })).toContainText("Filial Compras QA");
  await chooseStore(page, "Compras QA", "compras-e2e");
  await signOut();
  await page.goto(bookmark!);
  await signIn(page, "owner");
  await expect(page).toHaveURL((url) => url.pathname + url.search === bookmark);
  await expect(page.getByRole("heading", { name: "Pedidos em conferência" })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "Loja", exact: true })).toContainText("Filial Compras QA");
});

test.describe("mobile purchases", () => {
  test.use({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });

  test("owner reaches both destinations from the drawer", async ({ page }) => {
    await page.goto("/");
    await signIn(page, "owner");
    await chooseStore(page, "Compras QA", "compras-e2e");
    const purchases = await openPurchases(page);
    await purchases.getByRole("link", { name: receiving }).tap();
    await expect(page.getByRole("heading", { name: "Pedidos em conferência" })).toBeVisible();
    await openPurchases(page);
    await purchases.getByRole("link", { name: seasonal }).tap();
    await expect(page.getByLabel("Coleção planejada")).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
  });

  test("seller can switch out of a store with no views and has no purchase access", async ({ page }) => {
    await page.goto("/");
    await signIn(page, "ana");
    await chooseStore(page, "Loja sem Catálogo", "compras-sem-catalogo-e2e");
    const drawer = page.getByRole("dialog", { name: "franquiliza" });
    if (await drawer.isVisible()) {
      await drawer.getByRole("button", { name: "Fechar painel" }).click();
      await expect(drawer).toBeHidden();
    }
    await expect(page.getByText("Nenhuma área disponível nesta loja")).toBeVisible();
    await chooseStore(page, "Compras QA", "compras-e2e");
    await expect(page.getByRole("heading", { name: "Escalas e presença" })).toBeVisible();
    const menu = await openMenu(page);
    await expect(menu.getByRole("button", { name: "Vitrine digital" })).toBeVisible();
    await expect(menu.getByRole("button", { name: "Compras", exact: true })).toHaveCount(0);
    await page.goto("/?view=receiving&store_id=compras-e2e");
    await expect(page.getByText("Seu acesso nesta loja não inclui esta área de compras.")).toBeVisible();
    await expect(page.getByRole("button", { name: "Nova conferência" })).toHaveCount(0);
    expect(await apiStatus(page, "/stores/compras-e2e/receiving/orders")).toBe(403);
    expect(await apiStatus(page, "/stores/compras-e2e/seasonal/sources")).toBe(403);
  });
});
