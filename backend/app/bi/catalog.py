"""One server-side permission catalog for topic discovery and report access."""

TOPICS = {
    "sales": (
        "Vendas",
        "bi_sales:read",
        "Receita, ritmo, comparação e detalhamento das vendas.",
    ),
    "sellers": (
        "Equipe de vendas",
        "bi_sales:read",
        "Resultados, ticket e evolução por vendedor.",
    ),
    "inventory": (
        "Estoque",
        "bi_inventory:read",
        "Disponibilidade, cobertura e necessidade de reposição.",
    ),
    "customers": (
        "Clientes",
        "bi_customers:read",
        "Recorrência, coortes e oportunidades de relacionamento.",
    ),
    "purchases": (
        "Compras",
        "bi_purchases:read",
        "Pedidos de compra, recebimentos e fornecedores.",
    ),
    "forecast": (
        "Previsão",
        "bi_forecast:read",
        "Demanda prevista, validação e incerteza da estimativa.",
    ),
    "working-capital": (
        "Capital de giro",
        "bi_working_capital:read",
        "Trajetória contratual, movimento bancário e posição operacional.",
    ),
    "cash": (
        "Caixa",
        "bi_cash:read",
        "Movimentos financeiros efetivos e compromissos futuros.",
    ),
    "receivables": (
        "Contas a receber",
        "bi_receivables:read",
        "Vencimentos, atrasos e recebimentos esperados.",
    ),
    "payables": (
        "Contas a pagar",
        "bi_payables:read",
        "Compromissos, atrasos e concentração de pagamentos.",
    ),
    "marketing": (
        "Marketing",
        "bi_marketing:read",
        "Retenção, segmentos e base com consentimento.",
    ),
}

PERMISSIONS = {permission: label for label, permission, _ in TOPICS.values()}
PERMISSIONS.update(
    {
        "bi_customers:write": "Registrar e corrigir abordagens e próximas ações de clientes",
        "bi_sales:self": "Consultar somente as próprias vendas e resultados",
        "bi_cost:read": "Consultar custos e valorização referencial de estoque",
        "bi_margin:read": "Consultar margens comerciais de vendas",
        "bi_customer_identity:read": "Identificar clientes em relatórios de relacionamento",
    }
)

ROLE_GRANTS = {
    "manager": {
        "bi_customers:write",
        "bi_sales:read",
        "bi_inventory:read",
        "bi_customers:read",
        "bi_forecast:read",
        "bi_customer_identity:read",
    },
    "coordinator": {"bi_sales:read"},
    "salesperson": {"bi_sales:self"},
    "operations": {"dashboard:read", "bi_inventory:read"},
    "procurement": {
        "bi_inventory:read",
        "bi_purchases:read",
        "bi_forecast:read",
        "bi_cost:read",
    },
    "finance": {
        "dashboard:read",
        "bi_sales:read",
        "bi_working_capital:read",
        "bi_cash:read",
        "bi_receivables:read",
        "bi_payables:read",
        "bi_cost:read",
        "bi_margin:read",
    },
    "marketing": {
        "bi_customers:write",
        "dashboard:read",
        "bi_customers:read",
        "bi_marketing:read",
        "bi_customer_identity:read",
    },
}


def available_topics(grants):
    grants = set(grants)
    return [
        {
            "id": key,
            "label": label,
            "description": description,
            "scope": "self" if permission not in grants else "store",
        }
        for key, (label, permission, description) in TOPICS.items()
        if permission in grants
        or (permission == "bi_sales:read" and "bi_sales:self" in grants)
    ]
