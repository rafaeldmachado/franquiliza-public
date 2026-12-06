import { expect, test, type Page } from "@playwright/test";

async function productDialog(page: Page) {
  await page.goto("/lojas/vitrine-e2e");
  await page.getByRole("button", { name: "Agora não" }).click();
  const opener = page.getByRole("button", { name: "Ampliar foto de Vestido Flora" });
  await expect(opener).toBeVisible();
  const photoSpace = (await opener.boundingBox())!;
  expect(Math.abs(photoSpace.width - photoSpace.height)).toBeLessThanOrEqual(1);
  const dialog = page.getByRole("dialog", { name: "Vestido Flora" });
  return {
    opener,
    dialog,
    zoom: dialog.getByRole("button", { name: "Ampliar foto", exact: true }),
    photo: dialog.getByRole("img", { name: "Vestido Flora" }),
  };
}

test("opens the product details, zooms and adds the exact variant to the bag", async ({ page }) => {
  const { opener, dialog, zoom, photo } = await productDialog(page);
  await opener.click();
  await expect(photo).toBeVisible();
  await expect.poll(() => photo.evaluate((image: HTMLImageElement) => image.naturalWidth))
    .toBeGreaterThan(0);
  for (const value of ["Ref. FLORA-42", "Vestido", "Cor Rosa", "Vestido de algodão com bolsos.", "Tamanho"]) {
    await expect(dialog.getByText(value, { exact: true })).toBeVisible();
  }

  await expect(zoom).toHaveCSS("cursor", "zoom-in");
  await zoom.click({ position: { x: 65, y: 75 } });
  await expect(zoom).toHaveAttribute("aria-pressed", "true");
  await expect(zoom).toHaveCSS("cursor", "zoom-out");
  await expect(photo).toHaveCSS("transform", "matrix(2, 0, 0, 2, 0, 0)");
  const origin = await photo.evaluate((image) => getComputedStyle(image).transformOrigin);
  await zoom.hover({ position: { x: 180, y: 190 } });
  await expect(photo).not.toHaveCSS("transform-origin", origin);

  const firstPhoto = await photo.evaluate((image: HTMLImageElement) => image.src);
  await page.keyboard.press("ArrowRight");
  await expect(photo).not.toHaveJSProperty("src", firstPhoto);
  await expect(zoom).toHaveAttribute("aria-pressed", "false");
  await dialog.getByRole("button", { name: "Próximo item de Vestido Flora" }).click();
  await expect(dialog.getByLabel("Vídeo de Vestido Flora")).toHaveJSProperty("controls", true);
  await expect(zoom).toHaveCount(0);
  await dialog.getByRole("button", { name: "Próximo item de Vestido Flora" }).click();
  await zoom.focus();
  await page.keyboard.press("Enter");
  await expect(zoom).toHaveAttribute("aria-pressed", "true");
  await page.keyboard.press("Space");
  await expect(zoom).toHaveAttribute("aria-pressed", "false");

  await dialog.getByRole("button", { name: /Adicionar Vestido Flora.* · 8,.*139,90/ }).click();
  await expect(dialog.getByText("1 na sacola", { exact: true })).toBeAttached();
  await page.keyboard.press("Escape");
  await expect(opener).toBeFocused();
  await page.getByRole("button", { name: "Sacola (1)", exact: true }).click();
  const item = page.getByRole("dialog", { name: "Sacola" }).getByRole("listitem");
  await expect(item).toContainText("Cor Rosa · 8");
  await expect(item).toContainText("139,90");
});

test.describe("small touch screen", () => {
  test.use({ viewport: { width: 320, height: 568 }, isMobile: true, hasTouch: true });

  test("toggles zoom by touch and respects the available stock", async ({ page }) => {
    const { opener, dialog, zoom, photo } = await productDialog(page);
    await opener.tap();
    await zoom.tap();
    await expect(zoom).toHaveAttribute("aria-pressed", "true");
    await expect(photo).toHaveCSS("transform", "matrix(2, 0, 0, 2, 0, 0)");
    const bounds = await zoom.boundingBox();
    if (!bounds) throw new Error("Zoom target is outside the viewport");
    const x = bounds.x + bounds.width / 2;
    const y = bounds.y + bounds.height / 2;
    const origin = await photo.evaluate((image) => getComputedStyle(image).transformOrigin);
    const client = await page.context().newCDPSession(page);
    await client.send("Input.dispatchTouchEvent", { type: "touchStart", touchPoints: [{ x, y }] });
    await client.send("Input.dispatchTouchEvent", {
      type: "touchMove",
      touchPoints: [{ x: x + 40, y: y - 30 }],
    });
    await client.send("Input.dispatchTouchEvent", { type: "touchEnd", touchPoints: [] });
    await expect(photo).not.toHaveCSS("transform-origin", origin);
    await expect(zoom).toHaveAttribute("aria-pressed", "true");
    await zoom.tap();
    await expect(zoom).toHaveAttribute("aria-pressed", "false");
    const size = dialog.getByRole("button", { name: /Adicionar Vestido Flora.* · 6,/ });
    await size.tap();
    await expect(size).toBeDisabled();
    expect(await dialog.evaluate((element) => element.scrollWidth === element.clientWidth)).toBe(true);
    await dialog.getByRole("button", { name: "Fechar diálogo" }).tap();
    await expect(dialog).toBeHidden();
  });
});
