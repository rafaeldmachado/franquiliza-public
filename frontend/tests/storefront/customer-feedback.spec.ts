import { expect, test, type Page } from "@playwright/test";
import { chooseStore, openMenu, signIn } from "../receiving/purchase-flow";

const shop = "/lojas/vitrine-preferencias-e2e";
const dress = "Vestido Denim Flora";
const phone = "11988880123";
const shopper = "Ana Lima";
const sizeKey = "franquiliza:facets:v1:vitrine-preferencias-e2e:variant%3ATAMANHO";

test.use({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });

test("remembers available sizes, shares the current photo, and stores opt-in likes", async ({ page, context, browser }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.addInitScript(() => {
    Object.defineProperty(navigator, "share", { value: undefined });
  });
  await page.goto(shop);
  const header = page.getByRole("banner");
  const customer = page.getByRole("dialog", { name: "Curta suas peças favoritas" });
  await customer.getByRole("button", { name: "Agora não" }).click();
  await expect(header.getByRole("button", { name: "Curtidas" })).toHaveCount(0);
  await header.getByRole("button", { name: "Cadastrar" }).click();
  await customer.getByRole("textbox", { name: "Nome (opcional)" }).fill(shopper);
  await customer.getByRole("textbox", { name: "Celular com DDD" }).fill(phone);
  await customer.getByRole("checkbox", { name: /Quero receber novidades/ }).click();
  await customer.getByRole("button", { name: "Cadastrar" }).click();
  await expect(customer).toBeHidden();
  await expect(page.getByRole("heading", { name: dress })).toBeVisible();

  const size = page.getByRole("button", { name: /^Tamanho/ });
  await size.click();
  const sizes = page.getByRole("menu");
  await sizes.getByRole("menuitemcheckbox", { name: "6", exact: true }).click();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("button", { name: "Meninos", exact: true })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Bermuda Rio" })).toHaveCount(0);

  await size.click();
  await sizes.getByRole("menuitemcheckbox", { name: "8", exact: true }).click();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("heading", { name: "Bermuda Rio" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Meninos", exact: true })).toBeVisible();
  await page.reload();
  await expect(size).toHaveText("Tamanhos (2)");
  await expect(header.getByRole("button", { name: shopper }).getByText(shopper)).toBeVisible();
  const headerControls = header.getByRole("button");
  const labels = await headerControls.evaluateAll((buttons) => buttons.map((button) => button.getAttribute("aria-label")));
  expect(labels).toEqual([shopper, "Curtidas", "Sacola (0)"]);
  const heart = page.getByRole("button", { name: `Curtir ${dress}` });
  const cover = page.getByRole("img", { name: dress, exact: true });
  await expect(heart).toBeVisible();
  const heartBounds = (await heart.boundingBox())!;
  const coverBounds = (await cover.boundingBox())!;
  expect(heartBounds.y).toBeGreaterThan(coverBounds.y + coverBounds.height / 2);
  expect(heartBounds.x).toBeGreaterThan(coverBounds.x + coverBounds.width / 2);
  await heart.click();
  await expect(heart).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByRole("dialog")).toHaveCount(0);

  await page.getByRole("button", { name: `Ampliar foto de ${dress}` }).click();
  const detail = page.getByRole("dialog", { name: dress });
  const photo = detail.getByRole("img", { name: dress });
  const initialPhoto = await photo.getAttribute("src");
  const priority = await page.evaluate(async (url) => {
    const result = await fetch("/api/v1/public/stores/vitrine-preferencias-e2e?page=1").then((response) => response.json());
    return result.products.find((item: { image: string }) => item.image === url)?.photo_priority[url!];
  }, initialPhoto);
  expect(priority).toBe(0);
  await detail.getByRole("button", { name: `Próxima foto de ${dress}` }).click();
  const currentPhoto = await photo.getAttribute("src");
  expect(currentPhoto).not.toBe(initialPhoto);
  await expect(detail.getByRole("button", { name: "Curtida", exact: true })).toHaveAttribute("aria-pressed", "true");
  await detail.getByRole("button", { name: "Compartilhar" }).click();
  await expect(detail.getByText("Link copiado.")).toBeVisible();
  const shared = await page.evaluate(() => navigator.clipboard.readText());
  expect(new URL(shared).pathname).toBe(shop);
  expect(new URL(shared).searchParams.get("foto")).toMatch(/^[a-f0-9]{24}$/);

  const recipient = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  try {
    const opened = await recipient.newPage();
    await opened.goto(shared);
    const sharedDialog = opened.getByRole("dialog", { name: dress });
    await expect(sharedDialog.getByRole("img", { name: dress })).toHaveAttribute("src", currentPhoto!);
    await sharedDialog.getByRole("button", { name: "Fechar diálogo" }).click();
    await opened.getByRole("button", { name: "Agora não" }).click();
    await expect(opened.getByRole("heading", { name: "Bermuda Rio" })).toBeVisible();
    expect(new URL(opened.url()).search).toBe("");
  } finally {
    await recipient.close();
  }

  await detail.getByRole("button", { name: "Fechar diálogo" }).click();
  await page.getByRole("button", { name: "Curtidas", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Bermuda Rio" })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: dress })).toBeVisible();
  await page.evaluate((key) => {
    const saved = JSON.parse(localStorage.getItem(key)!);
    saved["value:8"] = Date.now() - 200 * 86400_000;
    localStorage.setItem(key, JSON.stringify(saved));
  }, sizeKey);
  await page.reload();
  await expect(size).toHaveText("Tamanhos (1)");
  await expect(page.getByRole("heading", { name: "Bermuda Rio" })).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);

  await page.getByRole("button", { name: shopper }).click();
  await page.getByRole("button", { name: "Remover meu cadastro" }).click();
  await expect(header.getByRole("button", { name: "Cadastrar" })).toBeVisible();
  await expect(header.getByRole("button", { name: "Curtidas" })).toHaveCount(0);

  const desktop = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  try {
    const admin = await desktop.newPage();
    await admin.goto("/");
    await signIn(admin, "manager");
    await chooseStore(admin, "Vitrine Preferências QA", "vitrine-preferencias-e2e");
    const menu = await openMenu(admin);
    await menu.getByRole("button", { name: "Vitrine digital", exact: true }).click();
    await admin.getByRole("tab", { name: "Atividade", exact: true }).click();
    await expect(admin.getByLabel("Curtidas e descurtidas")).toContainText("0 curtidas · 1 descurtida");
    const contact = admin.getByRole("row").filter({ hasText: shopper });
    await expect(contact.getByText("Descadastrado")).toBeVisible();
    const contactButton = contact.getByRole("button", { name: shopper });
    await contactButton.click();
    const history = admin.getByRole("dialog", { name: `Curtidas de ${shopper}` });
    await expect(history.getByText(dress, { exact: false })).toBeVisible();
    await expect(history.getByText("Descurtida", { exact: true })).toBeVisible();
    await history.getByRole("button", { name: "Fechar diálogo" }).click();
    await expect(contactButton).toBeFocused();

    await admin.getByRole("tab", { name: "Publicação", exact: true }).click();
    await admin.getByText("Grupos de opções de Tamanho", { exact: true }).click();
    const sizeGroups = admin.getByRole("form", { name: "Grupos de Tamanho", exact: true });
    await sizeGroups.getByRole("button", { name: "Adicionar grupo" }).click();
    await sizeGroups.getByRole("textbox", { name: "Nome do grupo 1" }).fill("Infantil");
    await sizeGroups.getByRole("textbox", { name: "Valores do grupo 1" }).fill("8, 6");
    await sizeGroups.getByRole("button", { name: "Salvar grupos" }).click();
    await expect(admin.getByText("Alterações salvas", { exact: true })).toBeVisible();

    const storefront = await desktop.newPage();
    await storefront.goto(shop);
    await storefront.getByRole("button", { name: "Agora não" }).click();
    const search = (await storefront.getByRole("searchbox", { name: "Buscar produtos" }).boundingBox())!;
    const sizesTrigger = storefront.getByRole("button", { name: "Tamanhos", exact: true });
    const trigger = (await sizesTrigger.boundingBox())!;
    expect(Math.abs((search.y + search.height / 2) - (trigger.y + trigger.height / 2))).toBeLessThan(3);
    await sizesTrigger.click();
    const infant = storefront.getByRole("group", { name: "Infantil", exact: true });
    const choices = infant.getByRole("menuitemcheckbox");
    await expect(choices).toHaveText(["8", "6"]);
    const headingInset = await infant.getByText("Infantil", { exact: true }).evaluate(
      (element) => parseFloat(getComputedStyle(element).paddingInlineStart),
    );
    const optionInset = await choices.first().evaluate(
      (element) => parseFloat(getComputedStyle(element).paddingInlineStart),
    );
    expect(optionInset).toBeGreaterThan(headingInset);

    const grouping = sizeGroups.getByRole("combobox", { name: "Agrupar por" });
    await grouping.click();
    await admin.getByRole("option", { name: "Grupo", exact: true }).click();
    await sizeGroups.getByRole("textbox", { name: "Nome do grupo 1" }).fill("Vestidos da loja");
    const selectedGroups = sizeGroups.getByRole("button", { name: "Valores do grupo 1", exact: true });
    await expect(selectedGroups).toBeEnabled();
    await selectedGroups.click();
    await admin.getByRole("menuitemcheckbox", { name: /vestido/i }).click();
    await admin.keyboard.press("Escape");
    await sizeGroups.getByRole("button", { name: "Adicionar grupo" }).click();
    await sizeGroups.getByRole("textbox", { name: "Nome do grupo 2" }).fill("Outras roupas");
    await sizeGroups.getByRole("button", { name: "Valores do grupo 2", exact: true }).click();
    await expect(admin.getByRole("menuitemcheckbox", { name: /vestido/i })).toHaveCount(0);
    await admin.getByRole("menuitemcheckbox", { name: /bermuda/i }).click();
    await admin.keyboard.press("Escape");
    await sizeGroups.getByRole("button", { name: "Salvar grupos" }).click();
    await expect(admin.getByText("Alterações salvas", { exact: true })).toBeVisible();

    await admin.getByText("Grupos de opções de Categoria", { exact: true }).click();
    const categoryGroups = admin.getByRole("form", { name: "Grupos de Categoria", exact: true });
    await categoryGroups.getByRole("combobox", { name: "Agrupar por" }).click();
    await admin.getByRole("option", { name: "Cor", exact: true }).click();
    await categoryGroups.getByRole("button", { name: "Adicionar grupo" }).click();
    await categoryGroups.getByRole("textbox", { name: "Nome do grupo 1" }).fill("Produtos rosa");
    const colors = categoryGroups.getByRole("button", { name: "Valores do grupo 1", exact: true });
    await expect(colors).toBeEnabled();
    await colors.click();
    await admin.getByRole("menuitemcheckbox", { name: "Rosa", exact: true }).click();
    await admin.keyboard.press("Escape");
    await categoryGroups.getByRole("button", { name: "Salvar grupos" }).click();
    await expect(admin.getByText("Alterações salvas", { exact: true })).toBeVisible();
    await expect(sizeGroups.getByRole("combobox", { name: "Agrupar por" })).toContainText("Grupo");

    await storefront.reload();
    await storefront.getByRole("combobox", { name: "Categoria", exact: true }).click();
    const pinkProducts = storefront.getByRole("group", { name: "Produtos rosa", exact: true });
    await expect(pinkProducts.getByRole("option", { name: /vestido/i })).toBeVisible();
    await expect(storefront.getByRole("group", { name: "Vestidos da loja", exact: true })).toHaveCount(0);
    await storefront.keyboard.press("Escape");
    await sizesTrigger.click();
    const dresses = storefront.getByRole("group", { name: "Vestidos da loja", exact: true });
    const others = storefront.getByRole("group", { name: "Outras roupas", exact: true });
    await expect(others.getByRole("menuitemcheckbox", { name: "8", exact: true })).toBeVisible();
    await dresses.getByRole("menuitemcheckbox", { name: "8", exact: true }).click();
    await storefront.keyboard.press("Escape");
    await expect(storefront.getByRole("heading", { name: dress })).toBeVisible();
    await expect(storefront.getByRole("heading", { name: "Bermuda Rio" })).toHaveCount(0);

    await storefront.reload();
    await expect(storefront.getByRole("button", { name: "Tamanhos (1)", exact: true })).toBeVisible();
    await expect(storefront.getByRole("heading", { name: dress })).toBeVisible();
    await expect(storefront.getByRole("heading", { name: "Bermuda Rio" })).toHaveCount(0);
  } finally {
    await desktop.close();
  }
});

test("restores only the configured gift-shop filter", async ({ page }) => {
  await page.goto("/lojas/presentes-e2e");
  await page.getByRole("button", { name: "Agora não" }).click();
  const placeholder = page.getByRole("button", { name: "Ver detalhes de Cartão floral" });
  await expect(placeholder).toBeVisible();
  const photoSpace = (await placeholder.boundingBox())!;
  expect(Math.abs(photoSpace.width - photoSpace.height)).toBeLessThanOrEqual(1);
  const packaging = page.getByRole("button", { name: /^Embalagem/ });
  await packaging.click();
  const filters = page.getByRole("menu");
  await filters.getByRole("menuitemcheckbox", { name: "Papel" }).click();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("heading", { name: "Caixa para presente" })).toHaveCount(0);
  const category = page.getByRole("combobox", { name: "Categoria" });
  await category.click();
  await expect(page.getByRole("option", { name: "Kits", exact: true })).toBeVisible();
  await expect(page.getByRole("option", { name: "Caixas", exact: true })).toHaveCount(0);
  await page.getByRole("option", { name: "Cartões" }).click();
  await expect(page.getByRole("heading", { name: "Kit de chá" })).toHaveCount(0);

  await packaging.click();
  await expect(filters.getByRole("menuitemcheckbox", { name: "Papel" })).toBeVisible();
  await expect(filters.getByRole("menuitemcheckbox", { name: "Madeira" })).toHaveCount(0);
  await expect(filters.getByRole("group", { name: "Caixas de madeira" })).toHaveCount(0);
  await page.keyboard.press("Escape");

  await page.getByRole("searchbox", { name: "Buscar produtos" }).fill("sem correspondência QA");
  await expect(page.getByText("Nenhum produto encontrado", { exact: true })).toBeVisible();
  await expect(category).toContainText("Cartões");
  await category.click();
  await expect(page.getByRole("option", { name: "Todos", exact: true })).toBeVisible();
  await page.keyboard.press("Escape");
  await packaging.click();
  await expect(filters.getByRole("menuitemcheckbox", { name: "Papel" })).toBeChecked();
  await page.keyboard.press("Escape");

  await page.reload();
  await expect(packaging).toHaveText("Embalagem (1)");
  await expect(page.getByRole("heading", { name: "Cartão floral" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Kit de chá" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Caixa para presente" })).toHaveCount(0);
  expect(await page.evaluate(() => Object.keys(localStorage).filter((key) => key.startsWith("franquiliza:facets:")))).toEqual([
    "franquiliza:facets:v1:presentes-e2e:variant%3AEMBALAGEM",
  ]);

  const reminder = "franquiliza:customer:v1:presentes-e2e:remind-at";
  const reminderAt = await page.evaluate((key) => Number(localStorage.getItem(key)), reminder);
  expect(reminderAt - Date.now()).toBeGreaterThan(29 * 86400_000);
  await page.evaluate(() => sessionStorage.clear());
  await page.reload();
  const enrollment = page.getByRole("dialog", { name: "Curta suas peças favoritas" });
  await expect(page.getByRole("heading", { name: "Cartão floral" })).toBeVisible();
  await expect(enrollment).toBeHidden();
  await page.evaluate((key) => localStorage.setItem(key, String(Date.now() - 1)), reminder);
  await page.reload();
  await enrollment.getByRole("textbox", { name: "Celular com DDD" }).fill("11988880456");
  await enrollment.getByRole("button", { name: "Cadastrar" }).click();
  await expect(page.getByRole("banner").getByText("+5511988880456")).toBeVisible();
});

async function controlCatalogPagination(page: Page) {
  await page.addInitScript(() => {
    const NativeObserver = window.IntersectionObserver;
    window.IntersectionObserver = class extends NativeObserver {
      private callback?: EventListener;
      constructor(callback: IntersectionObserverCallback, options?: IntersectionObserverInit) {
        super(callback, options);
        if (options?.rootMargin === "480px 0px") {
          this.callback = () => callback([{ isIntersecting: true } as IntersectionObserverEntry], this);
        }
      }
      observe(target: Element) {
        if (!this.callback) super.observe(target);
        else window.addEventListener("test:catalog-bottom", this.callback);
      }
      disconnect() {
        if (this.callback) window.removeEventListener("test:catalog-bottom", this.callback);
        super.disconnect();
      }
    };
  });
}

test("places a card with broken photos after working photos across pages", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  try {
    const page = await context.newPage();
    await controlCatalogPagination(page);
    await page.goto("/lojas/vitrine-e2e");
    await page.getByRole("button", { name: "Agora não" }).click();
    const audience = page.getByRole("group", { name: "Público" });
    const filters = page.getByRole("group", { name: "Filtros do catálogo" });
    expect((await audience.boundingBox())!.x).toBeLessThan((await filters.boundingBox())!.x);

    const broken = "/api/v1/public/stores/vitrine-e2e/assets/test-broken-cover.jpg";
    let releaseBroken!: () => void;
    const brokenResponse = new Promise<void>((resolve) => { releaseBroken = resolve; });
    await context.route(`**${broken}`, async (route) => {
      await brokenResponse;
      await route.fulfill({ status: 404 });
    });
    await context.route("**/api/v1/public/stores/vitrine-e2e?*", async (route) => {
      const url = new URL(route.request().url());
      const pageNumber = url.searchParams.get("page");
      url.searchParams.set("page", "1");
      const response = await route.fetch({ url: url.href });
      const result = await response.json();
      if (pageNumber === "2") {
        result.next_page = null;
        result.products = [result.products.find((item: { name: string }) => item.name === "Bermuda Rio")];
        Object.assign(result.products[0], { id: "next-product", group_id: null, name: "Bermuda Lago" });
      } else {
        result.next_page = 2;
        for (const item of result.products) {
          if (item.name === "Vestido Flora") {
            Object.assign(item, { image: broken, images: [broken], videos: [] });
          } else if (item.name === "Bermuda Rio") {
            Object.assign(item, { image: broken, images: [broken, item.image], photo_priority: { [broken]: 0 } });
          }
        }
      }
      await route.fulfill({ response, json: result });
    });
    const coverRequest = page.waitForRequest((request) => request.url().endsWith(broken));
    await page.getByRole("combobox", { name: "Ordenar" }).click();
    await page.getByRole("option", { name: "Maior preço" }).click();
    await coverRequest;
    const titles = page.locator("#catalog h3:visible");
    try {
      await expect(titles).toHaveCount(0);
    } finally {
      releaseBroken();
    }
    await expect(titles).toHaveText(["Bermuda Rio"]);
    await expect(page.getByRole("img", { name: "Bermuda Rio" })).not.toHaveAttribute("src", broken);
    await page.getByRole("button", { name: "Ver mais produtos" }).click();
    await expect(titles).toHaveText(["Bermuda Rio", "Bermuda Lago", "Vestido Flora"]);
    await expect(page.getByRole("button", { name: "Ver detalhes de Vestido Flora" })).toBeVisible();
  } finally {
    await context.close();
  }
});

test("a failure in the product dialog preserves the catalog and scroll", async ({ browser }) => {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  try {
    const page = await context.newPage();
    await controlCatalogPagination(page);
    await page.goto("/lojas/vitrine-e2e");
    await page.getByRole("button", { name: "Agora não" }).click();
    const broken = "/api/v1/public/stores/vitrine-e2e/assets/test-failing.jpg";
    await context.route(`**${broken}`, (route) => route.fulfill({ status: 404 }));
    let nextRequests = 0;
    await context.route("**/api/v1/public/stores/vitrine-e2e?*", async (route) => {
      const params = new URL(route.request().url()).searchParams;
      if (params.get("page") !== "1") {
        if (params.get("page") === "2") nextRequests += 1;
        await route.continue();
        return;
      }
      const response = await route.fetch();
      const result = await response.json();
      result.next_page = 2;
      for (const item of result.products) {
        if (item.name !== "Vestido Flora") continue;
        Object.assign(item, { images: [item.image, broken], videos: [], photo_priority: { [item.image]: 0 } });
      }
      await route.fulfill({ response, json: result });
    });
    await page.getByRole("combobox", { name: "Ordenar" }).click();
    await page.getByRole("option", { name: "Maior preço" }).click();
    const opener = page.getByRole("button", { name: "Ampliar foto de Vestido Flora" });
    const cards = page.locator("#catalog h3:visible");
    const order = ["Vestido Flora", "Bermuda Rio"];
    await expect(cards).toHaveText(order);
    await opener.scrollIntoViewIfNeeded();
    const scroll = await page.evaluate(() => window.scrollY);
    await opener.click();
    const dialog = page.getByRole("dialog", { name: "Vestido Flora" });
    await expect(dialog).toBeVisible();
    await page.evaluate(() => window.dispatchEvent(new Event("test:catalog-bottom")));
    const photo = dialog.getByRole("img", { name: "Vestido Flora" });
    const cover = await photo.getAttribute("src");
    const failedPhoto = page.waitForResponse((response) => response.url().endsWith(broken));
    await dialog.getByRole("button", { name: "Próxima foto de Vestido Flora" }).click();
    expect((await failedPhoto).status()).toBe(404);
    await expect(photo).toHaveAttribute("src", cover!);
    await expect(cards).toHaveText(order);
    await dialog.getByRole("button", { name: "Fechar diálogo" }).click();
    await expect(dialog).toBeHidden();
    await expect(opener).toBeFocused();
    await page.evaluate(() => window.dispatchEvent(new Event("test:catalog-bottom")));
    await expect(cards).toHaveText(order);
    expect(await page.evaluate(() => window.scrollY)).toBeCloseTo(scroll);
    expect(nextRequests).toBe(0);

    const nextPage = page.waitForResponse((response) => {
      const url = new URL(response.url());
      return url.pathname.endsWith("/vitrine-e2e") && url.searchParams.get("page") === "2";
    });
    await page.getByRole("button", { name: "Ver mais produtos" }).click();
    expect((await nextPage).ok()).toBe(true);
    expect(nextRequests).toBe(1);
    await expect(cards).toHaveText(order);
  } finally {
    await context.close();
  }
});
