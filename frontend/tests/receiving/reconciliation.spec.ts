import { expect, test, type Page } from "@playwright/test";
import { resolve } from "node:path";
import { chooseStore, openPurchases, signIn } from "./purchase-flow";

const invoiceXml = resolve("../backend/tests/fixtures/reconciliation/nota.xml");

async function openReceiving(page: Page, user: string, name: string, store: string) {
  await page.goto("/");
  await signIn(page, user);
  await chooseStore(page, name, store);
  const purchases = await openPurchases(page);
  await expect(purchases.getByRole("link", { name: "Compras sazonais" })).toHaveCount(0);
  await purchases.getByRole("link", { name: "Conferência de compras" }).click();
  await expect(
    page.getByRole("heading", { name: "Pedidos em conferência" }),
  ).toBeVisible();
}

async function select(page: Page, label: string, option: string | RegExp) {
  await page.getByRole("combobox", { name: label, exact: true }).click();
  await page.getByRole("option", { name: option }).click();
}

async function uploadInvoice(page: Page) {
  await page.getByLabel("XML da NF-e").setInputFiles(invoiceXml);
  await page.getByRole("button", { name: "Importar NF-e" }).click();
  await expect(
    page.getByRole("heading", { name: "NF-e 10", exact: true }),
  ).toBeVisible();
}

async function countParcel(page: Page, label: string, quantity: string) {
  await page
    .getByRole("button", { name: "Contar volume", exact: true })
    .click();
  await page.getByLabel("Identificador do volume").fill(label);
  await select(page, "Produto", /Camiseta sintética/);
  await page.getByLabel(/Quantidade contada/).fill(quantity);
  await page.getByRole("button", { name: "Adicionar item contado" }).click();
  await page.getByRole("button", { name: "Salvar contagem" }).click();
  await expect(
    page.getByRole("heading", { name: label, exact: true }),
  ).toBeVisible();
}

test("receives two volumes against one NF-e and reconciles the scoped ERP movement", async ({
  page,
}) => {
  await openReceiving(page, "manager", "Recebimento QA", "receiving-e2e");
  await page
    .getByRole("button", { name: "Nova conferência", exact: true })
    .click();
  await select(page, "Pedido de compra", /QA-141/);
  await page.getByRole("button", { name: "Usar pedido de compra" }).click();
  await expect(
    page.getByRole("heading", { name: "Pedido QA-141" }),
  ).toBeVisible();
  await uploadInvoice(page);
  await uploadInvoice(page);
  await expect(
    page.getByText("Esta NF-e já está vinculada ao pedido.", { exact: false }),
  ).toBeVisible();

  await countParcel(page, "Pacote A", "1");
  await expect(page.getByText("Contado", { exact: true }).last()).toBeVisible();
  await page.getByRole("button", { name: "Aceitar volume" }).click();
  await expect(page.getByText("Aceito", { exact: true }).last()).toBeVisible();
  await countParcel(page, "Pacote B", "3");
  await page.getByRole("button", { name: "Aceitar volume" }).click();
  await page
    .getByRole("button", { name: "Concluir conferência da NF-e" })
    .click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Concluir conferência", exact: true })
    .click();
  await expect(
    page.getByRole("table", { name: "Aceite e entrada no estoque" }),
  ).toContainText("Conforme");
  await expect(
    page.getByText("Entrada 124578", { exact: false }),
  ).toBeVisible();
  await expect(
    page
      .getByRole("table", { name: "Quantidades do pedido" })
      .getByText("Conforme", { exact: true }),
  ).toHaveCount(2);

  await page.getByRole("button", { name: "Editar condições" }).click();
  await page
    .getByRole("button", { name: "Adicionar parcela acordada" })
    .click();
  await page
    .getByRole("button", { name: "Adicionar parcela acordada" })
    .click();
  await page
    .getByLabel("Dias após a emissão", { exact: true })
    .first()
    .fill("30");
  await page
    .getByLabel("Dias após a emissão", { exact: true })
    .last()
    .fill("61");
  await page
    .getByLabel("Total acordado das parcelas (R$)", { exact: true })
    .fill("100,00");
  await page.getByRole("button", { name: "Salvar condições" }).click();
  await expect(
    page.getByText("Vencimento diferente na parcela 2.", { exact: true }),
  ).toBeVisible();
});

test.describe("mobile receiving", () => {
  test.use({
    viewport: { width: 390, height: 844 },
    isMobile: true,
    hasTouch: true,
  });

  test("maps a supplier spreadsheet, flags and rejects a damaged parcel", async ({
    page,
  }) => {
    await openReceiving(page, "operacoes", "Recebimento Planilha QA", "receiving-sheet-e2e");
    await page
      .getByRole("button", { name: "Nova conferência", exact: true })
      .click();
    await select(page, "Origem do pedido", "Planilha do pedido");
    await page.getByLabel("Arquivo do pedido", { exact: true }).setInputFiles({
      name: "pedido.csv",
      mimeType: "text/csv",
      buffer: Buffer.from("Desc;Código;Qtd;UOM\nCamiseta;SKU-EXEMPLO;4;UN\n"),
    });
    await page.getByLabel("Referência do pedido").fill("PLANILHA MOBILE");
    await select(page, "Coluna de produto", /Código/);
    await select(page, "Coluna de quantidade", /Qtd/);
    await select(page, "Coluna de unidade", /UOM/);
    await page.getByRole("button", { name: "Verificar mapeamento" }).click();
    await expect(page.getByText("1 linha pronta para importar.")).toBeVisible();
    await page.getByRole("button", { name: "Importar pedido" }).click();
    await expect(
      page.getByRole("heading", { name: "Pedido PLANILHA MOBILE" }),
    ).toBeVisible();
    await uploadInvoice(page);
    await expect(page.getByText("Condições de pagamento", { exact: true })).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Editar condições" })).toHaveCount(0);
    await countParcel(page, "Pacote avariado", "2");
    await page.getByLabel(/Motivo da pendência ou recusa/).fill("Caixa aberta");
    await page.getByRole("button", { name: "Sinalizar", exact: true }).click();
    await expect(page.getByText("Sinalizado", { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "Recusar volume" }).click();
    await expect(page.getByText("Recusado", { exact: true })).toBeVisible();
    await expect(
      page.getByText("Sem entrada de compra atribuível à chave da NF-e."),
    ).toBeVisible();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBe(390);
  });
});
