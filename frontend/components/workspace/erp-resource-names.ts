const resources: Record<string, string> = {
  branches: "Lojas",
  products: "Produtos",
  services: "Serviços",
  parties: "Clientes e fornecedores",
  sellers: "Vendedores",
  categories: "Categorias",
  units: "Unidades de medida",
  sales_orders: "Vendas",
  purchase_orders: "Pedidos de compra",
  outbound_movements: "Saídas de estoque",
  inbound_movements: "Entradas de estoque",
  sales_returns: "Devoluções",
  stock_adjustments: "Ajustes de estoque",
  inventory_current: "Estoque disponível",
  inventory_history: "Histórico de estoque",
  reservations: "Reservas",
  costs: "Custos",
  epcs: "Identificadores de produtos",
  receivables: "Contas a receber",
  payables: "Contas a pagar",
  cash_accounts: "Caixa e contas",
  erp_users: "Usuários do ERP",
  cash_reconciliations: "Conferências de caixa",
  accounting_entries: "Lançamentos contábeis",
  accounting_accounts: "Plano de contas",
  paid_advances: "Adiantamentos pagos",
  received_advances: "Adiantamentos recebidos",
  bank_slips: "Boletos",
  payment_plans: "Planos de pagamento",
  card_agreements: "Condições de cartão",
  vouchers: "Vales",
  voucher_uses: "Utilizações de vales",
  goods_invoices: "Notas de mercadorias",
  service_invoices: "Notas de serviços",
  utility_invoices: "Notas de consumo",
  consumer_receipts: "Cupons fiscais",
  voided_invoice_numbers: "Numerações fiscais inutilizadas",
  price_lists: "Tabelas de preços",
  promotions: "Promoções",
  price_configurations: "Regras de preço",
  sale_configurations: "Configurações de venda",
  quotes: "Orçamentos",
};
export function resourceName(name: string) {
  if (name === "fiscal_files") return "Arquivos fiscais";
  if (name === "price_items") return "Preços das tabelas";
  const [kind, reference] = name.split(":");
  if (kind === "invoice_xml") return `XML da nota · referência ${reference}`;
  if (kind === "invoice_cancel_xml")
    return `XML de cancelamento · referência ${reference}`;
  if (kind === "prices") return `Tabela de preços · referência ${reference}`;
  return resources[name] || "Dados do ERP";
}
