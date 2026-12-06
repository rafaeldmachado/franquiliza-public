import {
  expect,
  test,
  type Page,
  type APIRequestContext,
} from "@playwright/test";
import { rename, writeFile } from "node:fs/promises";
import { join } from "node:path";

const web = "http://127.0.0.1:53187";
const issuer = "http://127.0.0.1:58087/realms/franquiliza";
const mail = "http://127.0.0.1:58026";
const team = "/?view=team&store_id=e2e-a";
const storeApi = "/api/v1/stores/e2e-a";
const fixturePassword = "Local-fixture-7823!";

async function signIn(page: Page, username: string, password = fixturePassword) {
  await page.goto("/");
  await page.getByRole("button", { name: "Entrar com sua conta" }).click();
  await page.locator("#username").fill(username);
  await page.locator("#password").fill(password);
  await page.locator("#kc-login").click();
  await page.waitForURL((url) => url.origin === web && url.pathname === "/");
  await expect
    .poll(async () => (await api(page, "/api/v1/me")).status)
    .toBe(200);
}

async function api(page: Page, path: string, method = "GET", data?: object) {
  return page.evaluate(
    async ({ path, method, data, issuer }) => {
      const entry = sessionStorage.getItem(
        `oidc.user:${issuer}:franquiliza-web`,
      );
      const headers: Record<string, string> = {};
      if (entry)
        headers.Authorization = `Bearer ${JSON.parse(entry).access_token}`;
      if (data) headers["Content-Type"] = "application/json";
      const response = await fetch(path, {
        method,
        headers,
        body: data ? JSON.stringify(data) : undefined,
      });
      return { status: response.status, body: await response.json() };
    },
    { path, method, data, issuer },
  );
}

async function messageIds(request: APIRequestContext, email: string) {
  const response = await request.get(`${mail}/api/v1/search`, {
    params: { query: `to:${email}` },
  });
  expect(response.ok()).toBeTruthy();
  const body = await response.json();
  return (body.messages ?? []).map(
    (message: { ID: string }) => message.ID,
  ) as string[];
}

function erpRow(id: number, name: string, branches = [9], active = true) {
  return {
    id,
    ativo: active,
    idsEntidadesPermitidas: branches,
    login: `erp-user-${id}`,
    terceiro: { id: 100 + id, nome: name, documento: "omit-document" },
  };
}

async function roster(...rows: ReturnType<typeof erpRow>[]) {
  const state = process.env.FQ_MEMBERS_STATE;
  if (!state)
    throw new Error(
      "Run scripts/ci/member-e2e.sh to provision isolated fixtures",
    );
  const file = join(state, "roster.json");
  await writeFile(`${file}.next`, JSON.stringify(rows));
  await rename(`${file}.next`, file);
}

test("desktop tenant owner creates a user and the recipient sets a password and signs in", async ({
  page,
  browser,
  request,
}) => {
  const email = "new-staff@example.test";
  const username = "new-staff";
  await signIn(page, "owner");
  await page.goto(team);
  const create = page.getByRole("button", {
    name: "Novo usuário",
    exact: true,
  });
  await expect(create).toBeEnabled();
  await create.focus();
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog", { name: "Novo usuário" });
  await expect(dialog).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(create).toBeFocused();
  await create.click();
  await dialog.getByLabel("Nome do colaborador").fill("Nova Vendedora");
  await dialog.getByLabel("Nome de usuário").fill(username);
  await dialog.getByLabel("E-mail", { exact: true }).fill(email);
  await dialog.getByRole("button", { name: "Criar acesso" }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByText("Nova Vendedora", { exact: true })).toBeVisible();
  expect(
    (
      await api(page, `${storeApi}/members`, "POST", {
        name: "Nova Vendedora",
        email: email.toUpperCase(),
        username,
        role: "salesperson",
      })
    ).status,
  ).toBe(200);
  await expect
    .poll(async () => (await messageIds(request, email)).length)
    .toBe(1);

  const [messageId] = await messageIds(request, email);
  const message = await (
    await request.get(`${mail}/api/v1/message/${messageId}`)
  ).json();
  const actionLink =
    /https?:\/\/[^\s<>"']+\/login-actions\/action-token\?[^\s<>"']+/.exec(
      message.Text,
    )?.[0];
  expect(actionLink).toBeTruthy();
  expect(new URL(actionLink!).origin).toBe(new URL(issuer).origin);
  const recipient = await browser.newContext();
  try {
    const account = await recipient.newPage();
    await account.goto(actionLink!);
    const continueLink = account.getByRole("link", {
      name: /continue|proceed/i,
    });
    if (await continueLink.isVisible()) await continueLink.click();
    const password = "New-fixture-password-286!";
    await account.locator("#password-new").fill(password);
    await account.locator("#password-confirm").fill(password);
    await account
      .locator('form input[type="submit"], form button[type="submit"]')
      .click();
    await expect(
      account.getByRole("heading", { name: /account has been updated/i }),
    ).toBeVisible();
    await recipient.clearCookies();
    await signIn(account, username, password);
    const profile = await api(account, "/api/v1/me");
    expect(
      profile.body.stores.map((store: { id: string }) => store.id),
    ).toEqual(["e2e-a"]);
    expect((await api(account, `${storeApi}/members`)).status).toBe(403);
  } finally {
    await recipient.close();
  }
});

test("mobile ERP linking preserves the role and reconciles suspension, return and revocation", async ({
  page,
  browser,
  request,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await roster(
    erpRow(1, "Pessoa ERP"),
    erpRow(2, "Outra filial", [22]),
    erpRow(3, "Usuário inativo", [9], false),
  );
  await signIn(page, "owner");
  await page.goto(team);
  await page.getByRole("button", { name: "Ativar sincronização" }).click();
  const erpSection = page.getByRole("region", { name: "Usuários do ERP" });
  await expect(erpSection.getByText("Pessoa ERP", { exact: true })).toBeVisible(
    { timeout: 20000 },
  );
  await expect(
    erpSection.getByText("Outra filial", { exact: true }),
  ).toHaveCount(0);
  await expect(
    erpSection.getByText("Usuário inativo", { exact: true }),
  ).toHaveCount(0);
  await erpSection.getByRole("button", { name: "Vincular acesso" }).click();
  const dialog = page.getByRole("dialog", { name: "Vincular usuário do ERP" });
  await dialog.getByRole("combobox", { name: "Conta do Franquiliza" }).click();
  await page.getByRole("option", { name: "Existing", exact: true }).click();
  await dialog.getByRole("button", { name: "Vincular acesso" }).click();
  await expect(dialog).toBeHidden();
  const access = page.getByRole("region", { name: "Acessos da loja" });
  await expect(
    access.getByText("Vinculado ao ERP", { exact: true }),
  ).toBeVisible();
  await expect(access.getByText("Operações", { exact: true })).toBeVisible();
  expect(await messageIds(request, "existing@example.test")).toHaveLength(0);

  const existing = await browser.newContext();
  try {
    const account = await existing.newPage();
    await signIn(account, "existing");
    await roster(erpRow(1, "Pessoa ERP", [22]));
    await erpSection
      .getByRole("button", { name: "Atualizar usuários" })
      .click();
    await expect(access.getByText("Suspenso pelo ERP")).toBeVisible({
      timeout: 20000,
    });
    expect((await api(account, `${storeApi}/products`)).status).toBe(403);
    expect((await api(account, "/api/v1/stores/e2e-b/products")).status).toBe(
      200,
    );

    await roster(erpRow(1, "Pessoa ERP atualizada"));
    await erpSection
      .getByRole("button", { name: "Atualizar usuários" })
      .click();
    await expect(
      access.getByText("Pessoa ERP atualizada", { exact: true }),
    ).toBeVisible({ timeout: 20000 });
    expect((await api(account, `${storeApi}/products`)).status).toBe(200);
    for (const width of [390, 320]) {
      await page.setViewportSize({ width, height: 844 });
      expect(
        await page.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
      ).toBe(true);
    }

    await access
      .getByRole("row")
      .filter({ hasText: "Pessoa ERP atualizada" })
      .getByRole("button", { name: "Revogar acesso" })
      .click();
    const revoke = page.getByRole("dialog", { name: "Revogar acesso à loja" });
    await revoke.getByRole("button", { name: "Revogar acesso" }).click();
    await expect(revoke).toBeHidden();
    await erpSection
      .getByRole("button", { name: "Atualizar usuários" })
      .click();
    await expect(
      erpSection.getByText("Pessoa ERP atualizada", { exact: true }),
    ).toBeVisible({ timeout: 20000 });
    expect((await api(account, `${storeApi}/products`)).status).toBe(403);

    await roster(
      erpRow(1, "Pessoa ERP atualizada"),
      erpRow(4, "Nova pessoa do ERP"),
    );
    await erpSection
      .getByRole("button", { name: "Atualizar usuários" })
      .click();
    await erpSection
      .getByRole("row")
      .filter({ hasText: "Nova pessoa do ERP" })
      .getByRole("button", { name: "Vincular acesso" })
      .click();
    const email = "erp-staff-104@example.test";
    const username = "erp-user-4";
    expect(await messageIds(request, email)).toHaveLength(0);
    await expect(dialog.getByLabel("Nome de usuário")).toHaveValue(username);
    await expect(dialog.getByLabel("E-mail", { exact: true })).toHaveCount(0);
    await dialog.getByRole("button", { name: "Vincular acesso" }).click();
    await expect(dialog).toBeHidden();
    await expect(
      access
        .getByRole("row")
        .filter({ hasText: "Nova pessoa do ERP" })
        .getByText("Vinculado ao ERP", { exact: true }),
    ).toBeVisible();
    await expect
      .poll(async () => (await messageIds(request, email)).length)
      .toBe(1);
    const [messageId] = await messageIds(request, email);
    const message = await (
      await request.get(`${mail}/api/v1/message/${messageId}`)
    ).json();
    const link = /https?:\/\/[^\s<>"']+\/login-actions\/action-token\?[^\s<>"']+/.exec(message.Text)?.[0];
    expect(link).toBeTruthy();
    expect(new URL(link!).origin).toBe(new URL(issuer).origin);
    const recipient = await browser.newContext();
    try {
      const account = await recipient.newPage();
      await account.goto(link!);
      const continueLink = account.getByRole("link", { name: /continue|proceed/i });
      if (await continueLink.isVisible()) await continueLink.click();
      const password = "Separate-franquiliza-password-41!";
      await account.locator("#password-new").fill(password);
      await account.locator("#password-confirm").fill(password);
      await account.locator('form input[type="submit"], form button[type="submit"]').click();
      await expect(account.getByRole("heading", { name: /account has been updated/i })).toBeVisible();

      await recipient.clearCookies();
      await account.goto(link!);
      await expect(account.locator("#password-new")).toHaveCount(0);
      await account.goto("/");
      await account.getByRole("button", { name: "Entrar com sua conta" }).click();
      await account.locator("#username").fill(email);
      await account.locator("#password").fill(password);
      await account.locator("#kc-login").click();
      await expect(account.getByText(/invalid username or password/i)).toBeVisible();
      await signIn(account, username, password);
      const profile = await api(account, "/api/v1/me");
      expect(profile.body.stores.map((store: { id: string }) => store.id)).toEqual(["e2e-a"]);
      expect((await api(account, `${storeApi}/members`)).status).toBe(403);
    } finally {
      await recipient.close();
    }
  } finally {
    await existing.close();
  }
});

test("employee and foreign owner cannot manage users, and a delegated admin cannot grant owner", async ({
  browser,
}) => {
  const payload = {
    name: "Unauthorized",
    role: "owner",
    email: "unauthorized@example.test",
  };
  for (const user of ["employee", "foreign-owner", "delegate"]) {
    const context = await browser.newContext();
    try {
      const page = await context.newPage();
      await signIn(page, user);
      expect(
        (await api(page, `${storeApi}/members`, "POST", payload)).status,
      ).toBe(403);
      if (user === "employee" || user === "foreign-owner") {
        expect((await api(page, `${storeApi}/members/erp-users`)).status).toBe(
          403,
        );
      } else {
        await page.goto(team);
        await page
          .getByRole("button", { name: "Novo usuário", exact: true })
          .click();
        await page.getByRole("combobox", { name: "Papel na loja" }).click();
        await expect(
          page.getByRole("option", { name: "Vendedor" }),
        ).toBeVisible();
        await expect(
          page.getByRole("option", { name: "Proprietário" }),
        ).toHaveCount(0);
      }
    } finally {
      await context.close();
    }
  }
});
