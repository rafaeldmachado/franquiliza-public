"""Pure Varejonline -> canonical mappings. Unknown fields survive in source storage."""

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from uuid import NAMESPACE_URL, uuid5

from ..erp_models import (
    Document,
    InventoryBalance,
    Location,
    Obligation,
    Party,
    Price,
    PriceList,
    PricingRule,
    Product,
    Reservation,
)
from .varejonline import BRASILIA, branch_of


def stable_id(connection_id, resource, external_id):
    return str(
        uuid5(NAMESPACE_URL, f"franquiliza:{connection_id}:{resource}:{external_id}")
    )


def decimal(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("invalid_decimal")
    try:
        result = Decimal(str(value))
    except InvalidOperation:
        raise ValueError("invalid_decimal") from None
    if (
        not result.is_finite()
        or abs(result) >= Decimal("1e20")
        or result.as_tuple().exponent < -8
    ):
        raise ValueError("decimal_out_of_range")
    return result


def parse_datetime(value):
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        result = value
    else:
        value = str(value)
        try:
            result = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            for pattern in (
                "%d-%m-%Y %H:%M:%S",
                "%d/%m/%Y %H:%M:%S",
                "%d-%m-%Y",
                "%d/%m/%Y",
            ):
                try:
                    result = datetime.strptime(value, pattern)
                    break
                except ValueError:
                    continue
            else:
                raise ValueError("invalid_date") from None
    return (
        result.replace(tzinfo=BRASILIA) if result.tzinfo is None else result
    ).astimezone(timezone.utc)


def parse_date(value):
    result = parse_datetime(value)
    return result.astimezone(BRASILIA).date() if result else None


def ident(value):
    if isinstance(value, dict):
        value = value.get("id")
    return str(value) if value is not None and value != "" else None


def first(p, *keys):
    return next((p[k] for k in keys if p.get(k) is not None), None)


def ref(resource, value):
    value = ident(value)
    return {"resource": resource, "external_id": value} if value is not None else None


def selected(p, mapping):
    return {dest: p[src] for src, dest in mapping.items() if src in p}


def document_lines(resource, p):
    groups = {
        "outbound_movement": ("mercadorias", "servicos"),
        "inbound_movement": (
            "itensDisponiveis",
            "itensIndisponiveis",
            "itensNaoEstocaveis",
        ),
        "sales_return": ("itensDevolvidos",),
        "stock_adjustment": ("produtos",),
    }.get(resource.canonical, ("itens", "servicos"))
    lines = []
    for group in groups:
        for index, line in enumerate(p.get(group) or []):
            product = line.get("produto")
            if isinstance(product, dict):
                product_id = ident(product)
                description = first(product, "descricao", "nome")
            else:
                product_id = ident(first(line, "produto", "idProduto", "idServico"))
                description = first(line, "descricao", "nome")
            line_key = f"{group}:{first(line, 'id', 'sequencia') if first(line, 'id', 'sequencia') is not None else index}"
            lines.append(
                dict(
                    line_key=line_key,
                    product_external_id=product_id,
                    description=description,
                    unit=line.get("unidade"),
                    quantity=decimal(first(line, "quantidade", "quantidadeAjuste")),
                    unit_price=decimal(first(line, "valorUnitario", "precoUnitario")),
                    total=decimal(line.get("valorTotal")),
                    discount=decimal(
                        first(line, "valorTotalDesconto", "valorDesconto")
                    ),
                    cost=decimal(line.get("valorCusto")),
                    seller_external_id=ident(
                        first(line, "idRepresentante", "representante")
                    ),
                    attributes={
                        **selected(
                            line,
                            {
                                "lotes": "lots",
                                "epcs": "epcs",
                                "serie": "serials",
                                "descontoDetalhes": "discount_details",
                                "cfop": "cfop",
                                "quantidadeAnterior": "previous_quantity",
                                "valorDescontoItem": "item_discount",
                                "valorDescontoRateado": "order_discount_allocated",
                                "valorCustoRateado": "cost_allocated",
                                "valorFreteRateado": "freight_allocated",
                                "valorTotalFrete": "freight",
                                "valorTotalSeguro": "insurance",
                                "valorTotalOutros": "other_charges",
                                "valorTotalAcrescimo": "surcharge",
                                "operacao": "operation",
                                "valor": "reported_return_value",
                            },
                        ),
                        "source_bucket": group,
                        "taxes": {
                            k: v
                            for k, v in line.items()
                            if k
                            in (
                                "icms",
                                "cofins",
                                "pis",
                                "ipi",
                                "iss",
                                "icmsst",
                                "icmssn",
                                "ibsCbs",
                            )
                            or k.startswith("valorTotalI")
                            or k in ("valorPIS", "valorICMS", "valorCOFINS", "valorIPI")
                        },
                    },
                    references={
                        k: v
                        for k, v in {
                            "product": ref(
                                "services"
                                if group == "servicos"
                                or line.get("idServico") is not None
                                else "products",
                                product_id,
                            ),
                            "sales_order": ref(
                                "sales_orders", line.get("idPedidoOrigem")
                            ),
                            "outbound_line": ref(
                                "outbound_movement_lines", line.get("idSaidaMercadoria")
                            ),
                            "price_list": ref("price_lists", line.get("tabelaPrecoId")),
                        }.items()
                        if v
                    },
                )
            )
    if len({line["line_key"] for line in lines}) != len(lines):
        raise ValueError("duplicate_line_identity")
    return lines


DOCUMENT_KINDS = {
    "sales_order",
    "purchase_order",
    "quote",
    "outbound_movement",
    "inbound_movement",
    "sales_return",
    "stock_adjustment",
    "goods_invoice",
    "service_invoice",
    "utility_invoice",
    "consumer_receipt",
    "cash_reconciliation",
}


def map_record(resource, p):
    kind = resource.canonical
    branch = branch_of(p)
    references = {}
    if kind == "product":
        variants = {
            str(v.get("nome", "")).upper(): v.get("valor")
            for v in p.get("valorAtributos") or []
        }
        # These legacy fields are provider vocabulary, not dedicated core columns.
        for source_key, trait in (("cor", "COR"), ("tamanho", "TAMANHO")):
            if p.get(source_key) is not None:
                variants.setdefault(trait, p[source_key])
        return (
            Product,
            dict(
                name=first(p, "descricao", "nome") or "",
                sku=first(p, "codigoInterno", "codigoSistema"),
                barcode=p.get("codigoBarras"),
                unit=p.get("unidade"),
                active=p.get("ativo"),
                stock_control=p.get("metodoControle"),
                parent_external_id=ident(p.get("produtoBase")),
                reference=first(
                    p, "codigoReferenciaBase", "codigoInterno", "codigoSistema"
                ),
                offering_type="service" if resource.name == "services" else "good",
                tracking_mode="none"
                if resource.name == "services"
                else {
                    "ESTOCAVEL": "quantity",
                    "LOTE": "lot",
                    "SERIE": "serial",
                    "NAO_ESTOCAVEL": "none",
                }.get(p.get("metodoControle"), "unknown"),
                variant_attributes=variants,
                classifications=[
                    {
                        "scheme": str(c.get("nivel", "")),
                        "code": ident(c),
                        "name": c.get("nome"),
                    }
                    for c in p.get("categorias") or []
                ],
                saleable=p.get(
                    "permiteVenda", True if resource.name == "services" else None
                ),
                is_parent=p.get("mercadoriaBase"),
                created_at=parse_datetime(p.get("dataCriacao")),
                attributes=selected(
                    p,
                    {
                        "valorAtributos": "variants",
                        "categorias": "categories",
                        "urlsFotosProduto": "images",
                        "unidadesProporcao": "unit_conversions",
                        "componentes": "components",
                        "descontoProgressivo": "quantity_discounts",
                        "dadosPorEntidade": "branch_settings",
                        "codigosBarraAdicionais": "additional_barcodes",
                        "preco": "default_price",
                        "precoVenda": "default_service_price",
                        "precoVariavel": "variable_price",
                        "tempoExecucaoMinimo": "minimum_execution_time",
                        "comissaoVenda": "service_commission_percent",
                        "tipoServicoJson": "federal_service_classification",
                        "tipoServicoMunicipioJson": "municipal_service_classification",
                        "descontoMaximo": "maximum_discount_percent",
                        "codigoNcm": "ncm",
                        "codigoNCM": "ncm",
                        "codigoCest": "cest",
                        "especificacao": "description",
                        "ativo": "active",
                        "codigoSKU": "sku_code",
                        "codigoReferenciaBase": "reference",
                        "produtoBase": "parent",
                        "descricaoSimplificada": "short_description",
                        "tags": "tags",
                        "classificacao": "classification",
                        "origem": "origin",
                        "unidadeCasasDecimais": "unit_decimal_places",
                        "custoReferencial": "reference_cost",
                        "custoUnitarioRoyalties": "unit_royalty_cost",
                        "comissao": "commission_percent",
                        "peso": "weight",
                        "altura": "height",
                        "largura": "width",
                        "comprimento": "length",
                        "fornecedores": "suppliers",
                        "controlaLote": "tracks_lots",
                        "controlaValidadeLote": "tracks_lot_expiry",
                        "produtoUsado": "used_condition",
                        "atributosProduto": "custom_attributes",
                        "idFabricante": "manufacturer_external_id",
                        "listCustoReferencial": "branch_costs",
                    },
                ),
                references={},
            ),
            [],
        )
    if kind == "seller":
        return (
            Party,
            dict(
                name=p.get("nome") or "",
                tax_id=p.get("documento"),
                roles=["seller"],
                references={"party": ref("parties", p.get("terceiroId"))},
                attributes=selected(
                    p,
                    {
                        "ativo": "active",
                        "perfilVendedor": "seller_profile",
                        "entidades": "locations",
                        "permiteVender": "sale_permissions",
                        "maximoDesconto": "maximum_discount",
                    },
                ),
            ),
            [],
        )
    if kind == "price_list":
        weight = p.get("peso")
        priority = (
            int(weight)
            if weight is not None and int(weight) > 8
            else (
                0
                if ident(p.get("id")) == "1"
                else 1
                + int(not p.get("permanente", False))
                + 4 * int(bool(p.get("promocao")))
            )
        )
        return (
            PriceList,
            dict(
                name=p.get("nome") or "",
                active=p.get("ativo") is True,
                available=p.get("disponivel") is True,
                deleted=p.get("excluido") is True,
                promotional=p.get("promocao") is True,
                permanent=p.get("permanente") is True,
                priority=priority,
                valid_from=parse_datetime(p.get("inicioVigencia")),
                valid_until=parse_datetime(p.get("fimVigencia")),
                location_ids=[str(v) for v in p.get("idsEntidades") or []],
                customer_classes=first(
                    p, "classificacoesCliente", "idsClassificacoesClientes"
                )
                or [],
                references={
                    "discount_reference": ref(
                        "price_lists", p.get("tabelaReferenciaDesconto")
                    )
                },
                attributes=selected(
                    p,
                    {
                        "compra": "purchase_only",
                        "exibirPercentualDesconto": "show_discount",
                    },
                ),
            ),
            [],
        )
    if kind == "pricing_rule":
        return (
            PricingRule,
            dict(
                rule_type=resource.name,
                name=first(p, "nome", "descricao") or "",
                active=first(p, "ativa", "ativo"),
                valid_from=parse_datetime(first(p, "inicioVigencia", "vigenciaInicio")),
                valid_until=parse_datetime(first(p, "fimVigencia", "vigenciaFim")),
                definition={
                    "calculation": p.get("tipoCalculo"),
                    "value": p.get("valor"),
                    "locations": first(p, "idsEntidades", "entidades") or [],
                    "customer_classes": first(
                        p, "idsClassificacoesClientes", "classificacoesCliente"
                    )
                    or [],
                    "conditions": p,
                },
                attributes={},
                references={},
            ),
            [],
        )
    if kind == "party":
        return (
            Party,
            dict(
                name=p.get("nome") or "",
                tax_id=p.get("documento"),
                roles=p.get("classes") or [],
                references={},
                attributes=selected(
                    p,
                    {
                        "emails": "emails",
                        "telefones": "phones",
                        "enderecos": "addresses",
                        "ativo": "active",
                        "excluido": "deleted",
                        "camposCustomizados": "custom_fields",
                        "autorizaReceberEmail": "email_consent",
                        "autorizaReceberSms": "sms_consent",
                        "autorizaReceberWhatsapp": "whatsapp_consent",
                        "nomeFantasia": "trading_name",
                        "tipoPessoa": "person_type",
                        "dataNascimento": "birth_date",
                        "dataCriacao": "created_at",
                        "categoria": "category",
                        "categoriasAdicionais": "additional_categories",
                        "marcas": "brands",
                        "dependentes": "dependents",
                        "limiteCredito": "credit_limit",
                        "participaProgramaFidelidade": "loyalty_consent",
                    },
                ),
            ),
            [],
        )
    if kind == "location":
        return (
            Location,
            dict(
                name=p.get("nome") or "",
                tax_id=p.get("documento"),
                location_type="branch",
                references={},
                attributes=selected(
                    p,
                    {
                        "ativa": "active",
                        "excluida": "deleted",
                        "idEmpresa": "company_external_id",
                        "permiteVendaEstoqueNegativo": "allows_negative_stock",
                    },
                ),
            ),
            [],
        )
    if kind.startswith("inventory_"):
        current = kind == "inventory_current"
        on_hand = decimal(p.get("saldoAtual") if current else p.get("quantidade"))
        reserved = decimal(p.get("quantidadeReservada")) if current else None
        return (
            InventoryBalance,
            dict(
                product_external_id=ident(p["produto"]),
                location_external_id=branch,
                balance_type="operational_current" if current else "physical_history",
                as_of=parse_date(p.get("data")),
                on_hand=on_hand,
                reserved=reserved,
                available=(
                    on_hand - reserved
                    if on_hand is not None and reserved is not None
                    else None
                ),
                in_transit=decimal(p.get("quantidadeEstoqueTransito")),
                minimum=decimal(p.get("estoqueMinimo")),
                maximum=decimal(p.get("estoqueMaximo")),
                attributes=selected(
                    p,
                    {
                        "epcsAtivos": "active_epcs",
                        "quantidadeEpcsAtivo": "active_epc_count",
                    },
                ),
                references={
                    "product": ref("products", p["produto"]),
                    "location": ref("branches", branch),
                },
            ),
            [],
        )
    if kind == "reservation":
        return (
            Reservation,
            dict(
                product_external_id=ident(p["produto"]),
                location_external_id=branch,
                quantity=decimal(p["qtde"]),
                active=p["ativo"],
                deleted=p.get("deletado", False),
                expires_at=parse_datetime(p.get("dataValidade")),
                attributes={},
                references={
                    "document": {
                        "source_type": p.get("tipoDocumento"),
                        "external_id": ident(p.get("idDocumento")),
                    },
                    "document_line_external_id": ident(p.get("idDocumentoItem")),
                },
            ),
            [],
        )
    if kind == "price":
        return (
            Price,
            dict(
                product_external_id=ident(p["produto"]),
                price_list_external_id=resource.name.split(":", 1)[1],
                currency="BRL",
                amount=decimal(p.get("preco")),
                active=p.get("ativo"),
                references={"product": ref("products", p["produto"])},
                attributes=selected(p, {"historico": "history"}),
            ),
            [],
        )
    if kind in ("payable", "receivable"):
        principal = decimal(p["valor"])
        if principal is None:
            raise ValueError("missing_principal")
        settled = decimal(p.get("valorBaixado"))
        composition = p.get("composicaoValorBaixado") or {}
        # Baixa may be renegotiation, offset, voucher or an actual payment. Prefer
        # explicit remaining balance; do not manufacture principal from cash totals.
        outstanding = decimal(composition.get("saldoDevedor"))
        closed = p.get("baixada") is True
        if outstanding is None and closed:
            outstanding = Decimal(0)
        status = (
            "settled"
            if closed
            else ("partial" if settled is not None and settled != 0 else "open")
        )
        data = dict(
            direction=kind,
            party_external_id=ident(p.get("terceiro")),
            location_external_id=branch,
            document_number=ident(p.get("numeroDocumento")),
            installment_number=p.get("numeroParcela"),
            installment_count=p.get("totalParcelas"),
            issued_on=parse_date(p.get("dataEmissao")),
            due_date=parse_date(p.get("dataVencimento")),
            currency="BRL",
            principal=principal,
            settled_amount=settled,
            outstanding=outstanding,
            status=status,
            attributes=selected(
                p,
                {
                    "tipoDocumento": "document_type",
                    "classificacoesContabeis": "accounting_allocations",
                    "historico": "description",
                    "valorTotalRetencoes": "withholding_total",
                    "idOperacaoFinanceira": "financial_operation_external_id",
                },
            ),
            references={
                "provision": ref("provisions", p.get("idProvisao")),
                "renegotiation": ref("renegotiations", p.get("idRenegociacao")),
            },
        )
        settlements = (
            [
                dict(
                    settled_on=parse_date(p.get("dataBaixa")),
                    amount=settled,
                    composition=composition,
                    attributes={"aggregate": True, "closed": closed},
                )
            ]
            if closed or settled or composition
            else []
        )
        return Obligation, data, settlements
    if kind in DOCUMENT_KINDS:
        is_invoice = kind in (
            "goods_invoice",
            "service_invoice",
            "utility_invoice",
            "consumer_receipt",
        )
        source_status = p.get("status")
        canceled = p.get("cancelado") is True or source_status == "CANCELADO"
        status = (
            "canceled"
            if canceled
            else (
                "authorized"
                if is_invoice and source_status == "EMITIDO"
                else "recorded"
            )
        )
        if is_invoice and source_status in ("ERRO", "ERRO_ENVIO"):
            status = "rejected" if source_status == "ERRO" else "pending"
        elif is_invoice and source_status in ("ENVIAR", "ENVIADO"):
            status = "pending"
        direction = (
            "inbound"
            if kind in ("inbound_movement", "purchase_order", "sales_return")
            else "outbound"
        )
        if is_invoice:
            direction = {"ENTRADA": "inbound", "SAIDA": "outbound"}.get(
                p.get("tipo"), "none"
            )
        if kind in ("stock_adjustment", "cash_reconciliation"):
            direction = "none"
        date_value = first(
            p,
            "data",
            "dataSaida",
            "dataPedidoCompra",
            "dataEmissao",
            "dataContagem",
            "dataOperacao",
        )
        party = ident(first(p, "cliente", "terceiro", "fornecedor"))
        if is_invoice:
            party = ident(
                first(p, "destinatario", "idTerceiroDestinatario")
                if direction == "outbound"
                else first(p, "remetente", "idTerceiroRemetente")
            )
        references = {
            k: v
            for k, v in {
                "sales_order": ref(
                    "sales_orders", first(p, "idPedido", "idPedidoOrigem")
                ),
                "outbound_movement": ref("outbound_movements", p.get("idSaida")),
                "inbound_movement": ref("inbound_movements", p.get("idEntradaGerada")),
                "provision": ref("provisions", p.get("idProvisao")),
                "party": ref("parties", party),
                "location": ref("branches", branch),
                "seller": ref("sellers", first(p, "representante", "idRepresentante")),
            }.items()
            if v
        }
        references.update(
            selected(
                p,
                {
                    "entradas": "inbound_movement_ids",
                    "saidas": "outbound_movement_ids",
                    "notasFiscais": "fiscal_documents",
                    "parcelas": "installments",
                    "idDevolucaoOnline": "online_return_external_id",
                    "idDevolucaoOffline": "offline_return_external_id",
                },
            )
        )
        return (
            Document,
            dict(
                kind=kind,
                operation=first(p, "tipoSaida", "tipoEntrada", "tipoMovimento", "tipo"),
                direction=direction,
                status=status,
                source_status=str(source_status) if source_status is not None else None,
                number=ident(
                    first(
                        p,
                        "numero",
                        "numeroDocumento",
                        "numeroPedidoCompra",
                        "numeroNotaFiscal",
                        "numeroNotafiscal",
                        "numeroNotaConsumo",
                        "numeroOrcamento",
                        "coo",
                    )
                ),
                business_date=parse_date(date_value),
                occurred_at=parse_datetime(
                    (str(date_value) + " " + p["horario"])
                    if date_value and len(str(date_value)) <= 10 and p.get("horario")
                    else date_value
                ),
                currency="BRL",
                total=decimal(p.get("valorTotal")),
                discount=decimal(p.get("valorDesconto")),
                tax=None,
                party_external_id=party,
                location_external_id=branch,
                fiscal_key=p.get("chave"),
                references=references,
                attributes=document_attributes(
                    p,
                    selected(
                        p,
                        {
                            "modelo": "fiscal_type",
                            "modeloDocumentoFiscal": "fiscal_model",
                            "serie": "series",
                            "protocolo": "authorization_protocol",
                            "retencoes": "withholdings",
                            "composicaoPagamento": "payment_composition",
                            "horario": "local_time",
                            "valorAdiantamento": "advance_tender",
                            "observacao": "notes",
                            "valorAcrescimo": "surcharge",
                            "statusConferencia": "cash_status",
                            "terminal": "terminal",
                            "instalacao": "terminal_installation",
                            "operacao": "cash_operation",
                            "valorDinheiro": "cash_amount",
                            "valorCheque": "check_amount",
                            "fechamentoCaixa": "cash_closing",
                            "motivo": "reason",
                            "observacaoPDV": "pos_notes",
                            "observacaoERP": "backoffice_notes",
                            "valorLiquido": "net_after_exchange_tenders",
                            "valorFrete": "freight",
                            "valorSeguro": "insurance",
                            "valorOutros": "other_charges",
                            "statusPedidoVenda": "order_status",
                            "tipoDevolucao": "return_origin",
                            "transporte": "shipping",
                            "dataAutorizacao": "authorized_on",
                        },
                    ),
                ),
            ),
            document_lines(resource, p),
        )
    return None, {}, []


def document_attributes(p, attributes):
    composition = p.get("composicaoPagamento") or {}
    tenders = {
        dest: decimal(first(composition, src) if src in composition else p.get(src))
        for src, dest in {
            "valorAdiantamento": "advance_tender",
            "valorTroca": "exchange_tender",
            "valorVoucher": "voucher_tender",
            "valorValePresente": "gift_tender",
        }.items()
    }
    attributes.update(
        {
            key: value if value is not None else Decimal(0)
            for key, value in tenders.items()
        }
    )
    net = decimal(p.get("valorLiquido"))
    attributes["legacy_bi_net"] = (
        net - attributes["advance_tender"] if net is not None else None
    )
    return attributes


def payment_components(p):
    result = []
    composition = p.get("composicaoValorBaixado") or {}

    def append(
        key,
        method,
        gross,
        net,
        when=None,
        number=None,
        count=None,
        kind="settlement_component",
        refs=None,
        attributes=None,
    ):
        result.append(
            dict(
                component_key=key,
                kind=kind,
                method=method,
                gross=decimal(gross),
                net=decimal(net),
                scheduled_on=parse_date(when),
                installment_number=number,
                installment_count=count,
                references=refs or {},
                attributes=attributes or {},
            )
        )

    for method, value in composition.items():
        if method == "cartoes":
            for index, card in enumerate(value):
                for installment_index, installment in enumerate(
                    card.get("recebimentoOperadoraCartao") or []
                ):
                    append(
                        f"card:{index}:{installment_index}",
                        "card",
                        installment.get("valorBruto"),
                        installment.get("valorLiquido"),
                        installment.get("dataVencimento"),
                        installment.get("numeroParcela"),
                        card.get("numParcelas"),
                        kind="expected_card_receipt",
                        refs={
                            "operator_obligation": ref(
                                "receivables",
                                installment.get("idParcelaOperadoraCartao"),
                            )
                        },
                        attributes=selected(
                            installment, {"nsu": "nsu", "autorizacao": "authorization"}
                        ),
                    )
        elif method in ("cheque", "pix", "boleto"):
            rows = value if isinstance(value, list) else [value]
            for index, item in enumerate(rows):
                if isinstance(item, dict):
                    amount = item.get("valor")
                    append(
                        f"{method}:{index}",
                        {"cheque": "check", "pix": "pix", "boleto": "bank_slip"}[
                            method
                        ],
                        amount,
                        amount,
                        first(item, "dataVencimento") or p.get("dataBaixa"),
                        attributes=item,
                    )
                else:
                    append(f"{method}:{index}", method, item, item, p.get("dataBaixa"))
        elif method in (
            "dinheiro",
            "cartao",
            "renegociacao",
            "baixaContabil",
            "adiantamentoRecebido",
            "voucher",
            "valePresente",
        ):
            if decimal(value) not in (None, Decimal(0)):
                append(
                    method,
                    {
                        "dinheiro": "cash",
                        "cartao": "card",
                        "renegociacao": "renegotiation",
                        "baixaContabil": "accounting_offset",
                        "adiantamentoRecebido": "advance",
                        "valePresente": "gift",
                        "voucher": "voucher",
                    }[method],
                    value,
                    value,
                    p.get("dataBaixa"),
                )
        # saldoDevedor is outstanding debt; idRenegociacao is an identifier. Neither is payment.
    return result
