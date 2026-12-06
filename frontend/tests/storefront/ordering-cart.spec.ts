import { expect, test, type Locator, type Page } from "@playwright/test";

async function signInToCatalog(page: Page) {
  await page.goto("/");
  await page.getByRole("button", { name: "Entrar com sua conta" }).click();
  await page.waitForURL(/\/protocol\/openid-connect\/auth/);
  await page.locator("#username").fill("manager");
  await page.locator("#password").fill("workforce-test-only");
  await page.locator("#kc-login").click();
  await expect(page.getByRole("button", { name: /^Account menu,/ })).toBeVisible();
  await page.goto("/?view=catalog&store_id=vitrine-e2e");
}

test("selects a ranking profile and publishes the catalog order immediately", async ({ page }) => {
  await page.goto("/lojas/vitrine-e2e");
  await page.getByRole("button", { name: "Agora não" }).click();
  const names = page.getByRole("heading", { name: /^(Vestido Flora|Bermuda Rio)$/ });
  await expect(names).toHaveText(["Bermuda Rio", "Vestido Flora"]);

  await signInToCatalog(page);
  await page.getByRole("tab", { name: "Ordenação" }).click();
  await page.getByRole("textbox", { name: "Nome do perfil" }).fill("Estoque antigo primeiro");
  await page.getByRole("combobox", { name: "Modelo de pesos" }).click();
  await page.getByRole("option", { name: "Girar estoque" }).click();
  await expect(page.getByRole("spinbutton", { name: "Peso · Idade do estoque" })).toHaveValue("30");
  await page.getByRole("button", { name: "Salvar perfil" }).click();

  const order = page.getByRole("combobox", { name: "Ordenar por" });
  await order.click();
  const patch = page.waitForResponse((response) =>
    response.url().endsWith("/storefront/display") && response.request().method() === "PATCH",
  );
  await page.getByRole("option", { name: "Perfil · Estoque antigo primeiro" }).click();
  expect((await patch).ok()).toBe(true);
  await expect(order).toContainText("Estoque antigo primeiro");
  await page.reload();
  await page.getByRole("tab", { name: "Ordenação" }).click();
  await expect(order).toContainText("Estoque antigo primeiro");

  await page.goto("/lojas/vitrine-e2e");
  await expect(names).toHaveText(["Vestido Flora", "Bermuda Rio"]);
});


test("catalog editor can save a photo from its HTTPS URL", async ({ page }) => {
  await signInToCatalog(page);
  await page.getByRole("tab", { name: "Imagens" }).click();
  await page.getByRole("textbox", { name: "SKU, referência ou nome" }).fill("FLORA-42");
  await page.getByRole("button", { name: "Buscar produto" }).click();
  await page.getByRole("combobox", { name: "Produto" }).click();
  await page.getByRole("option", { name: /^Vestido Flora/ }).first().click();
  const url = "https://ik.imagekit.io/example/flora.jpg";
  await page.getByRole("textbox", { name: "URL HTTPS da imagem" }).fill(url);
  await page.route("**/api/v1/stores/vitrine-e2e/products/*/image/link", async (route) => {
    expect(route.request().method()).toBe("PUT");
    expect(route.request().postDataJSON()).toEqual({ url });
    await route.fulfill({ json: { image: null, image_uploaded: true } });
  });
  await page.getByRole("button", { name: "Salvar imagem" }).click();
  await expect(page.getByText("Alterações salvas", { exact: true })).toBeVisible();
});

test.describe("mobile cart", () => {
  test.use({ viewport: { width: 320, height: 640 }, isMobile: true, hasTouch: true });

  test("toggles the main filter and opens the same WhatsApp consultation from both cart actions", async ({ page, context }) => {
    await context.route("https://wa.me/**", (route) => route.fulfill({ body: "WhatsApp" }));
    await page.goto("/lojas/vitrine-e2e");
    await page.getByRole("button", { name: "Agora não" }).tap();
    await expect(page.getByRole("button", { name: "Ver tudo", exact: true })).toHaveCount(0);
    const girls = page.getByRole("button", { name: "Meninas", exact: true });
    await expect(girls).toHaveAttribute("aria-pressed", "false");
    expect(await girls.evaluate((button) =>
      getComputedStyle(button.closest('[role="group"]')!).borderBottomWidth,
    )).toBe("1px");
    await girls.tap();
    await expect(girls).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByRole("heading", { name: "Bermuda Rio" })).toHaveCount(0);
    await girls.tap();
    await expect(girls).toHaveAttribute("aria-pressed", "false");
    await expect(page.getByRole("heading", { name: "Bermuda Rio" })).toBeVisible();

    await page.getByRole("button", { name: /Adicionar Vestido Flora.* · 8,/ }).tap();
    const toast = page.getByRole("group", { name: "Resumo da sacola" });
    const verifyWhatsApp = async (link: Locator, quantity: number) => {
      await expect(link).toHaveAttribute("target", "_blank");
      const opened = page.waitForEvent("popup");
      await link.tap();
      const popup = await opened;
      await popup.waitForLoadState();
      const destination = new URL(popup.url());
      expect(destination.origin + destination.pathname).toBe("https://wa.me/5511987654321");
      expect(destination.searchParams.get("text")).toContain(`${quantity} × Vestido Flora · ref. FLORA-42 · Cor Rosa · 8`);
      await popup.close();
    };
    await verifyWhatsApp(toast.getByRole("link", { name: "Enviar pelo WhatsApp" }), 1);
    await toast.getByRole("button", { name: "Ver sacola (1)" }).tap();
    const drawer = page.getByRole("dialog", { name: "Sacola" });
    await drawer.getByRole("button", { name: /Aumentar Vestido Flora/ }).tap();
    await verifyWhatsApp(drawer.getByRole("link", { name: "Enviar pelo WhatsApp" }), 2);
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(320);
  });
});
