"""Varejonline read adapter. Contract evidence: docs/ERP.md.

No URLs or arbitrary request parameters from ERP payloads are followed. The fixed
registry is also the capability boundary for connection configuration.
"""

from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

BASE_URL = "https://integrador.varejonline.com.br/apps/api/"
TOKEN_URL = "https://erp.varejonline.com.br/apps/oauth/token"
AUTHORIZATION_URL = "https://integrador.varejonline.com.br/apps/oauth/authorization"
PROVIDER = "varejonline"
BRASILIA = ZoneInfo("America/Sao_Paulo")
MAPPING_VERSION = 3
USER_ROSTER = "erp_users"


@dataclass(frozen=True)
class Resource:
    name: str
    path: str
    canonical: str = "raw"
    incremental: bool = True
    paginated: bool = True
    entity_filter: bool = False
    branch_required: bool = False
    params: dict = field(default_factory=dict)
    interval: int = 180
    singleton: bool = False
    object_response: bool = False
    allow_empty_page_body: bool = False


# Collect inactive, cancelled, deleted and already-settled records too. An ERP
# permission failure suspends only that stream, never the other business domains.
_RESOURCES = [
    Resource(
        "branches", "entidades", "location", params={"status": "ATIVO,INATIVO,EXCLUIDO"}
    ),
    Resource("products", "produtos", "product", params={"somenteAtivos": "false"}),
    Resource(
        "parties",
        "terceiros",
        "party",
        params={
            "carregarCamposCustomizados": "true",
            "status": "ATIVO,INATIVO,EXCLUIDO",
            "orderBy": "id",
        },
    ),
    Resource(
        "sales_orders",
        "pedidos",
        "sales_order",
        entity_filter=True,
        branch_required=True,
        params={
            "carregarPagamentos": "true",
            "carregarImpostosNota": "true",
            "orderBy": "id",
        },
    ),
    Resource(
        "outbound_movements",
        "saidas",
        "outbound_movement",
        entity_filter=True,
        branch_required=True,
    ),
    Resource(
        "inbound_movements",
        "entradas",
        "inbound_movement",
        entity_filter=True,
        branch_required=True,
    ),
    Resource(
        "sales_returns",
        "devolucoes",
        "sales_return",
        entity_filter=True,
        branch_required=True,
        params={"carregarImpostosNota": "true"},
    ),
    Resource(
        "purchase_orders",
        "pedidos-compra",
        "purchase_order",
        entity_filter=True,
        branch_required=True,
    ),
    Resource(
        "receivables",
        "contas-receber",
        "receivable",
        entity_filter=True,
        branch_required=True,
        params={"carregarLancamentoBaixa": "true"},
    ),
    Resource(
        "payables",
        "contas-pagar",
        "payable",
        entity_filter=True,
        branch_required=True,
        params={"carregarLancamentoBaixa": "true"},
    ),
    Resource(
        "goods_invoices",
        "notas-mercadoria",
        "goods_invoice",
        entity_filter=True,
        branch_required=True,
        params={"naoEscrituradas": "true", "orderBy": "id"},
    ),
    Resource(
        "service_invoices",
        "notas-servico",
        "service_invoice",
        branch_required=True,
        params={"naoEscrituradas": "true"},
    ),
    Resource(
        "consumer_receipts",
        "cupons-fiscais-emitidos",
        "consumer_receipt",
        branch_required=True,
    ),
    Resource(
        "inventory_history",
        "saldos-mercadorias",
        "inventory_history",
        entity_filter=True,
        branch_required=True,
    ),
    Resource(
        "inventory_current",
        "saldos-mercadorias/liquido",
        "inventory_current",
        entity_filter=True,
        branch_required=True,
        params={
            "carregarEstoqueEmTransito": "true",
            "carregarEstoqueMinimoMaximo": "true",
            "carregarQuantidadeReservada": "true",
            "carregarQuantidadeEpcs": "true",
            "somenteEpcFaltante": "false",
        },
    ),
    Resource(
        "reservations",
        "reserva-estoque",
        "reservation",
        branch_required=True,
        params={"somenteAtivas": "false"},
    ),
    Resource(
        "stock_adjustments",
        "ajuste-estoque",
        "stock_adjustment",
        entity_filter=True,
        branch_required=True,
    ),
    Resource(
        "costs",
        "custo-mercadoria",
        paginated=False,
        entity_filter=True,
        branch_required=True,
        interval=3600,
    ),
    Resource("price_lists", "tabelas-preco", "price_list", entity_filter=True),
    Resource("promotions", "acoes-promocionais", "pricing_rule", entity_filter=True),
    Resource("sellers", "representantes", "seller", entity_filter=True),
    Resource(
        "price_configurations",
        "tabelas-preco/configuracoes",
        "pricing_rule",
        entity_filter=True,
    ),
    Resource(
        "cash_reconciliations",
        "conferencias-caixa",
        "cash_reconciliation",
        entity_filter=True,
        branch_required=True,
    ),
    Resource("services", "servicos", "product"),
    Resource("categories", "categorias-produto", interval=3600),
    Resource("units", "unidades", interval=3600),
    Resource("payment_plans", "planos-pagamento", interval=3600),
    Resource("card_agreements", "negociacoes-cartao", interval=3600),
    Resource("accounting_accounts", "v2/conta-contabil", interval=3600),
    Resource(
        "accounting_entries", "lancamento-contabil", branch_required=True, interval=3600
    ),
    Resource(
        "cash_accounts",
        "contas-disponibilidade",
        incremental=False,
        entity_filter=True,
        branch_required=True,
        params={"exibirSaldo": "true"},
        interval=3600,
        allow_empty_page_body=True,
    ),
    Resource(
        "paid_advances",
        "adiantamentos-pagos",
        incremental=False,
        entity_filter=True,
        branch_required=True,
        interval=3600,
        allow_empty_page_body=True,
    ),
    Resource(
        "received_advances",
        "adiantamentos-recebidos",
        incremental=False,
        entity_filter=True,
        branch_required=True,
        interval=3600,
        allow_empty_page_body=True,
    ),
    Resource(
        "quotes",
        "orcamentos",
        "quote",
        incremental=False,
        entity_filter=True,
        branch_required=True,
        interval=3600,
    ),
    Resource(
        "utility_invoices",
        "notas-consumo",
        "utility_invoice",
        incremental=False,
        branch_required=True,
        interval=3600,
    ),
    Resource(
        "voided_invoice_numbers",
        "notas-mercadoria/inutilizacao",
        branch_required=True,
        interval=3600,
    ),
    Resource("epcs", "epcs", entity_filter=True, branch_required=True, interval=3600),
    Resource(
        "vouchers",
        "vouchers",
        entity_filter=True,
        params={"somenteAtivos": "false", "carregarUsos": "true"},
        interval=3600,
    ),
    Resource("sale_configurations", "configuracao-venda", interval=3600),
    Resource("bank_slips", "boletos", interval=3600),
    Resource(
        USER_ROSTER, "usuarios", incremental=False, entity_filter=True, branch_required=True,
        params={"status": "ATIVO"}, interval=900,
    ),
]
RESOURCES = {r.name: r for r in _RESOURCES}
DEFAULT_RESOURCES = tuple(name for name in RESOURCES if name != USER_ROSTER)


def resource_for(name: str) -> Resource:
    if name in RESOURCES:
        return RESOURCES[name]
    kind, _, external_id = name.partition(":")
    if not external_id or len(external_id) > 100 or not external_id.isdecimal():
        raise ValueError("unknown_resource")
    safe_id = quote(external_id, safe="")
    if kind == "prices":
        return Resource(
            name,
            f"tabelas-preco/{safe_id}/produtos",
            "price",
            params={"getHistorico": "true", "arredondar": "true"},
        )
    if kind in ("invoice_xml", "invoice_cancel_xml"):
        path = (
            "notas-mercadoria/xml/"
            if kind == "invoice_xml"
            else "notas-mercadoria/xml/cancelamento/"
        )
        return Resource(
            name,
            path + safe_id,
            incremental=False,
            paginated=False,
            singleton=True,
            interval=315360000,
        )
    raise ValueError("unknown_resource")


def format_date(value: datetime) -> str:
    return value.astimezone(BRASILIA).strftime("%d-%m-%Y %H:%M:%S")


def parameters(resource, branch_id, watermark, offset, page_size):
    params = dict(resource.params)
    if resource.entity_filter:
        params["entidades"] = branch_id
    if resource.incremental:
        params["alteradoApos"] = format_date(watermark)
    if resource.paginated:
        params.update(inicio=offset, quantidade=page_size)
    return params


def branch_of(item):
    entity = item.get("entidade")
    value = entity.get("id") if isinstance(entity, dict) else item.get("idEntidade")
    return str(value) if value is not None else None


def in_scope(resource, item, branch_id):
    if resource.name == "branches":
        return str(item.get("id")) == branch_id
    branch = branch_of(item)
    if branch is not None:
        return branch == branch_id
    # Tenant-wide reference data is shared within the authorized ERP company.
    # Financial/movement resources fail closed when their branch is missing.
    if resource.branch_required:
        raise ValueError("missing_branch")
    return True


def external_key(resource, item):
    if resource.name.startswith("invoice_"):
        return resource.name.split(":", 1)[1]
    if resource.name in ("inventory_current", "inventory_history", "costs"):
        product = str(item["produto"]["id"])
        branch = branch_of(item)
        if not branch:
            raise ValueError("missing_branch")
        key = f"{branch}:{product}"
        if resource.name != "inventory_current":
            if not item.get("data"):
                raise ValueError("missing_reference_date")
            # Normalize date separators so equivalent representations share identity.
            from .mapping import parse_date

            key += ":" + parse_date(item["data"]).isoformat()
        return key
    if resource.name == "cash_accounts":
        return f"{branch_of(item)}:{item['tipo']}:{item['codigo']}"
    if resource.canonical == "price":
        return str(item.get("idProduto") or item["produto"]["id"])
    if resource.name == "sales_returns":
        origin = item["tipoDevolucao"]
        if origin not in ("ONLINE", "OFFLINE"):
            raise ValueError("unknown_return_origin")
        return f"{origin}:{item['id']}"
    value = item["id"]
    if value is None or isinstance(value, (dict, list, bool)):
        raise ValueError("invalid_identity")
    return str(value)
