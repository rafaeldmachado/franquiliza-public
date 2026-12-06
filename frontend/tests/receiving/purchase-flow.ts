import { expect, type Page } from "@playwright/test";

export async function signIn(page: Page, username: string) {
  await page.getByRole("button", { name: "Entrar com sua conta" }).click();
  await page.locator("#username").fill(username);
  await page.locator("#password").fill("workforce-test-only");
  await page.locator("#kc-login").click();
  await expect(page.getByRole("navigation", { name: "Localização" })).toBeVisible();
}

export async function openMenu(page: Page) {
  const trigger = page.getByRole("button", { name: "Abrir menu", exact: true, includeHidden: true });
  const drawer = page.getByRole("dialog", { name: "franquiliza" });
  if ((await trigger.isVisible()) && (await trigger.getAttribute("aria-expanded")) !== "true") {
    await expect(drawer).toBeHidden();
    await trigger.click();
    await expect(drawer).toBeVisible();
  }
  return page.getByRole("navigation", { name: "Navegação principal" });
}

export async function chooseStore(page: Page, name: string, id: string) {
  await openMenu(page);
  const picker = page.getByRole("combobox", { name: "Loja", exact: true });
  await picker.click();
  const option = page.getByRole("option", { name, exact: true });
  if (await option.getAttribute("data-state") === "checked") {
    await page.keyboard.press("Escape");
    return;
  }
  await option.click();
  await expect(page).toHaveURL((url) => url.searchParams.get("store_id") === id);
}

export async function openPurchases(page: Page) {
  const menu = await openMenu(page);
  await menu.getByRole("button", { name: "Compras", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "franquiliza" })).toBeHidden();
  return page.getByRole("navigation", { name: "Compras", exact: true });
}

export async function apiStatus(page: Page, path: string) {
  return page.evaluate(async (path) => {
    const key = Object.keys(sessionStorage).find((key) => key.startsWith("oidc.user:"));
    if (!key) throw new Error("Expected a signed-in test account");
    const { access_token } = JSON.parse(sessionStorage.getItem(key)!);
    return (await fetch(`/api/v1${path}`, {
      headers: { Authorization: `Bearer ${access_token}` },
    })).status;
  }, path);
}
