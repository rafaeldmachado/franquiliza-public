"""Known-history recurrence, shared contact queue and observed purchase returns."""

import json
from decimal import Decimal

from .presentation import column, metric, one, report, rows, table

# The cohort estimate is a descriptive, smoothed historical return rate. It is
# deliberately not represented as causal uplift or a calibrated conversion score.
BASE = """WITH known AS MATERIALIZED (
 SELECT s.*,coalesce(s.source_net,s.commercial_net) AS relationship_value FROM s JOIN parties p ON p.external_id=s.customer_id
 WHERE s.day<=getvariable('bi_today') AND s.customer_id IS NOT NULL AND s.customer_id<>''
 AND coalesce(s.source_net,s.commercial_net)>0 AND NOT p.deleted
 AND coalesce(p.name,'')<>'' AND p.name NOT ILIKE '%divers%'),
 visits AS MATERIALIZED (SELECT customer_id,day,sum(relationship_value) AS amount,sum(revenue) AS adjusted_amount,count(*) AS orders FROM known GROUP BY 1,2),
 gaps AS (SELECT customer_id,day,date_diff('day',lag(day) OVER(PARTITION BY customer_id ORDER BY day),day) AS gap FROM visits),
 intervals AS (SELECT customer_id,median(gap) AS median_gap,count(*) AS intervals FROM gaps WHERE gap>0 GROUP BY 1),
 global_gap AS (SELECT coalesce(median(gap),90) AS median_gap FROM gaps WHERE gap>0),
 stats AS (SELECT customer_id,min(day) AS first_purchase,max(day) AS last_purchase,count(*) AS visits,sum(orders) AS orders,
 sum(amount) AS spend,sum(adjusted_amount) AS adjusted_spend,
 sum(amount) FILTER(WHERE day>getvariable('bi_today')-365) AS spend_12m,
 count(*) FILTER(WHERE day>getvariable('bi_today')-365) AS visits_12m FROM visits GROUP BY 1),
 cutoffs AS (SELECT (date_trunc('month',getvariable('bi_today'))-i*INTERVAL '1 month')::DATE AS cutoff FROM range(2,8) t(i)),
 training0 AS (SELECT c.cutoff,v.customer_id,count(*) FILTER(WHERE v.day<c.cutoff) AS frequency,
 max(v.day) FILTER(WHERE v.day<c.cutoff) AS last_day,bool_or(v.day>=c.cutoff AND v.day<c.cutoff+30) AS returned
 FROM cutoffs c CROSS JOIN visits v GROUP BY 1,2 HAVING count(*) FILTER(WHERE v.day<c.cutoff)>0),
 training AS (SELECT *,CASE WHEN cutoff-last_day<=30 THEN 0 WHEN cutoff-last_day<=60 THEN 1 WHEN cutoff-last_day<=90 THEN 2
 WHEN cutoff-last_day<=180 THEN 3 WHEN cutoff-last_day<=365 THEN 4 ELSE 5 END AS bucket,least(frequency,3) AS segment FROM training0),
 prior AS (SELECT avg(returned::INT) AS rate FROM training),
 cohorts AS (SELECT bucket,segment,count(*) AS sample,sum(returned::INT) AS returns FROM training GROUP BY 1,2),
 last_order AS (SELECT * EXCLUDE(position) FROM (SELECT customer_id,seller_id,day,
 row_number() OVER(PARTITION BY customer_id ORDER BY day DESC,try_cast(external_id AS BIGINT) DESC NULLS LAST,external_id DESC) AS position FROM known) ranked WHERE position=1),
 last_visit_sellers AS (SELECT k.customer_id,string_agg(DISTINCT k.seller_name,', ' ORDER BY k.seller_name) AS names
 FROM known k JOIN stats ON stats.customer_id=k.customer_id AND stats.last_purchase=k.day GROUP BY k.customer_id),
 assigned AS (SELECT last_order.customer_id,last_order.seller_id AS last_seller_id,coalesce(previous.name,'Não informado') AS previous_seller,
 coalesce(keep.external_id,draw.external_id) AS assigned_seller_id,coalesce(keep.name,draw.name) AS assigned_seller,
 CASE WHEN keep.external_id IS NOT NULL THEN 'Último responsável ativo' WHEN draw.external_id IS NOT NULL THEN 'Redistribuição estável' ELSE 'Revisar responsável' END AS assignment_reason
 FROM last_order LEFT JOIN sellers_source previous ON previous.external_id=last_order.seller_id
 LEFT JOIN sellers_source keep ON keep.external_id=last_order.seller_id AND keep.active
 LEFT JOIN LATERAL (SELECT external_id,name FROM sellers_source WHERE active AND keep.external_id IS NULL ORDER BY md5(getvariable('bi_assignment_seed')||':'||last_order.customer_id||':'||external_id),external_id LIMIT 1) draw ON true),
 profile_lines AS (SELECT known.customer_id,l.day,l.quantity,traits.description FROM known JOIN l ON l.document_id=known.id
 JOIN p ON p.external_id=l.product_id AND p.resource=l.product_resource
 LEFT JOIN LATERAL (SELECT string_agg(label||': '||value,' / ' ORDER BY dimension) AS description FROM (
 SELECT 'classification:'||(j.value->>'scheme') AS dimension,j.value->>'scheme' AS label,j.value->>'name' AS value FROM json_each(p.classifications) j
 WHERE list_contains(CAST(getvariable('bi_profile_fields') AS VARCHAR[]),'classification:'||(j.value->>'scheme'))
 UNION ALL SELECT 'variant:'||j.key AS dimension,j.key AS label,json_extract_string(j.value,'$') AS value FROM json_each(p.variants) j
 WHERE len(CAST(getvariable('bi_profile_fields') AS VARCHAR[]))=0 OR list_contains(CAST(getvariable('bi_profile_fields') AS VARCHAR[]),'variant:'||j.key)) dimensions) traits ON true
 WHERE l.day>getvariable('bi_today')-365 AND l.quantity>0),
 profiles AS (SELECT customer_id,string_agg(description||' ('||round(units,0)::VARCHAR||' un.; '||strftime(last_day,'%d/%m/%y')||')','; ' ORDER BY units DESC,last_day DESC,description) AS purchase_profile
 FROM (SELECT customer_id,description,sum(quantity) AS units,max(day) AS last_day FROM profile_lines WHERE description IS NOT NULL GROUP BY 1,2) grouped GROUP BY customer_id),
 base0 AS (SELECT stats.*,party.party_id,party.name,party.document,party.emails,party.phones,
 coalesce(party.whatsapp_consent,false) AS whatsapp_consent,coalesce(party.email_consent,false) AS email_consent,
 coalesce(party.sms_consent,false) AS sms_consent,
 (SELECT string_agg(coalesce(j.value->>'ddi','')||coalesce(j.value->>'ddd','')||coalesce(j.value->>'numero',''),'; ') FROM json_each(party.phones) j WHERE coalesce(j.value->>'numero','')<>'') AS phone_text,
 (SELECT string_agg(json_extract_string(j.value,'$'),'; ') FROM json_each(party.emails) j) AS email_text,
 coalesce(json_array_length(party.phones)>0,false) AS has_phone,coalesce(json_array_length(party.emails)>0,false) AS has_email,
 assigned.* EXCLUDE(customer_id),last_visit_sellers.names AS last_seller,profiles.purchase_profile,
 getvariable('bi_today')-stats.last_purchase AS recency_days,coalesce(intervals.median_gap,global_gap.median_gap) AS interval_days,coalesce(intervals.intervals,0) AS intervals,
 coalesce(cohorts.sample,0) AS sample,coalesce(cohorts.returns,0) AS cohort_returns,
 (coalesce(cohorts.returns,0)+20*prior.rate)/(coalesce(cohorts.sample,0)+20) AS return_rate,
 stats.spend/nullif(stats.orders,0) AS relationship_ticket,stats.adjusted_spend/nullif(stats.orders,0) AS ticket
 FROM stats JOIN parties party ON party.external_id=stats.customer_id CROSS JOIN global_gap CROSS JOIN prior
 LEFT JOIN intervals ON intervals.customer_id=stats.customer_id LEFT JOIN assigned ON assigned.customer_id=stats.customer_id
 LEFT JOIN last_visit_sellers ON last_visit_sellers.customer_id=stats.customer_id LEFT JOIN profiles ON profiles.customer_id=stats.customer_id
 LEFT JOIN cohorts ON cohorts.segment=least(stats.visits,3) AND cohorts.bucket=CASE WHEN getvariable('bi_today')-stats.last_purchase<=30 THEN 0
 WHEN getvariable('bi_today')-stats.last_purchase<=60 THEN 1 WHEN getvariable('bi_today')-stats.last_purchase<=90 THEN 2
 WHEN getvariable('bi_today')-stats.last_purchase<=180 THEN 3 WHEN getvariable('bi_today')-stats.last_purchase<=365 THEN 4 ELSE 5 END),
 classified AS (SELECT *,CASE WHEN recency_days<getvariable('bi_cooldown') THEN 'Compra recente'
 WHEN visits=1 AND recency_days<60 THEN 'Aguardar primeira recompra'
 WHEN visits>=2 AND recency_days<.8*interval_days THEN 'Antes do ritmo habitual'
 WHEN NOT(has_phone OR has_email) THEN 'Sem contato cadastrado'
 WHEN assigned_seller_id IS NULL THEN 'Revisar responsável'
 WHEN recency_days>greatest(180,2*interval_days) THEN 'Reativação cuidadosa'
 WHEN visits=1 THEN 'Estimular segunda visita' ELSE 'Janela de recorrência' END AS situation,
 relationship_ticket*return_rate AS potential,
 relationship_ticket*return_rate*CASE WHEN recency_days>2*interval_days THEN greatest(.1,exp(-(recency_days/nullif(interval_days,0)-2)/2)) ELSE least(1,recency_days/nullif(interval_days,0)) END AS priority FROM base0),
 contactable AS (SELECT classified.*,contact_state.last_at,contact_state.next_at,contact_state.next_action,contact_state.contact_id,
 contact_state.event_id,contact_state.outcome,coalesce(contact_state.agreed,false) AS agreed,
 coalesce(contact_state.opt_out,false) AS opt_out,coalesce(contact_state.invalid,false) AS invalid,
 contact_state.last_at+getvariable('bi_contact_pause')*INTERVAL '1 day' AS pause_until,
 CASE WHEN contact_state.opt_out THEN 'Não deseja contato' WHEN contact_state.invalid THEN 'Contato inválido'
 WHEN contact_state.next_at>getvariable('bi_actual_now') THEN 'Aguardar próxima ação'
 WHEN contact_state.last_at+getvariable('bi_contact_pause')*INTERVAL '1 day'>getvariable('bi_actual_now') THEN 'Pausa após abordagem' ELSE NULL END AS pause_reason
 FROM classified LEFT JOIN contact_state ON contact_state.customer_id=classified.customer_id)
"""
ELIGIBLE = "situation IN ('Janela de recorrência','Estimular segunda visita','Reativação cuidadosa') AND pause_reason IS NULL"


def live_tables(con, request):
    con.execute(
        """CREATE TEMP TABLE contact_state AS SELECT value->>'customer_id' AS customer_id,
    CAST(value->>'last_at' AS TIMESTAMPTZ) AS last_at,CAST(value->>'next_at' AS TIMESTAMPTZ) AS next_at,
    value->>'next_action' AS next_action,value->>'contact_id' AS contact_id,value->>'event_id' AS event_id,
    value->>'outcome' AS outcome,CAST(value->>'agreed' AS BOOLEAN) AS agreed,
    CAST(value->>'opt_out' AS BOOLEAN) AS opt_out,CAST(value->>'invalid' AS BOOLEAN) AS invalid
    FROM json_each(CAST(? AS JSON))""",
        [json.dumps(request.live_contacts)],
    )
    con.execute(
        """CREATE TEMP TABLE contact_events AS SELECT value->>'customer_id' AS customer_id,
    value->>'contact_id' AS contact_id,value->>'event_id' AS event_id,value->>'seller_id' AS seller_id,
    value->>'party_id' AS party_id,value->>'channel' AS channel,value->>'outcome' AS outcome,
    value->>'next_action' AS next_action,value->>'note' AS note,value->>'reason' AS reason,value->>'author' AS author,
    CAST(value->>'at' AS TIMESTAMPTZ) AS at,CAST(value->>'next_at' AS TIMESTAMPTZ) AS next_at,
    CAST(value->>'recorded_at' AS TIMESTAMPTZ) AS recorded_at,CAST(value->>'void' AS BOOLEAN) AS void,
    CAST(value->>'agreed' AS BOOLEAN) AS agreed FROM json_each(CAST(? AS JSON))
    WHERE getvariable('bi_seller_ids') IS NULL OR list_contains(CAST(getvariable('bi_seller_ids') AS VARCHAR[]),value->>'seller_id')""",
        [json.dumps(request.live_events)],
    )


def iso_times(items, *fields):
    # DuckDB timestamps are explicitly converted to UTC-naive to avoid optional pytz.
    from datetime import timezone

    for item in items:
        for key in fields:
            if item.get(key) is not None:
                item[key] = item[key].replace(tzinfo=timezone.utc).isoformat()
    return items


def results(con, request, meta):
    eligible = "timezone(getvariable('bi_timezone'),c.at)::DATE BETWEEN getvariable('bi_start') AND getvariable('bi_end') AND c.at<=getvariable('bi_actual_now')"
    summary = one(
        con,
        f"""SELECT count(*) AS contacts,count(DISTINCT customer_id) AS customers FROM contact_events c WHERE {eligible} AND NOT coalesce(void,false)""",
    )
    # Keep the TIMESTAMPTZ inside DuckDB; never fetch it through optional timezone adapters.
    con.execute(
        "SET VARIABLE bi_observed_cutoff=(SELECT least(CAST(? AS TIMESTAMPTZ),timezone(getvariable('bi_timezone'),(max(day)+1)::TIMESTAMP)) FROM s WHERE day<=getvariable('bi_today'))",
        [meta["now"]],
    )
    con.execute("""CREATE TEMP VIEW credited_sales AS SELECT s.id,s.number,s.customer_id,s.day,s.occurred_at,
        coalesce(s.source_net,s.commercial_net) AS amount,last_contact.contact_id,last_contact.seller_id,last_contact.at
        FROM s JOIN LATERAL (SELECT c.* FROM contact_events c WHERE c.customer_id=s.customer_id AND NOT coalesce(c.void,false)
        AND CASE WHEN s.occurred_at IS NOT NULL THEN s.occurred_at>c.at AND s.occurred_at<=c.at+INTERVAL '30 days'
        ELSE s.day>timezone(getvariable('bi_timezone'),c.at)::DATE AND s.day<=timezone(getvariable('bi_timezone'),c.at+INTERVAL '30 days')::DATE END
        ORDER BY c.at DESC,c.recorded_at DESC,c.contact_id DESC LIMIT 1) last_contact ON true
        WHERE coalesce(s.source_net,s.commercial_net)>0 AND s.day<=getvariable('bi_today') AND (s.occurred_at IS NULL OR s.occurred_at<=getvariable('bi_observed_cutoff'))
        AND timezone(getvariable('bi_timezone'),last_contact.at)::DATE BETWEEN getvariable('bi_start') AND getvariable('bi_end')""")
    credited = one(
        con,
        "SELECT count(*) AS orders,count(DISTINCT customer_id) AS customers,sum(amount) AS amount FROM credited_sales",
    )
    horizons = rows(
        con,
        f"""WITH anchors AS (SELECT customer_id,min(c.at) AS at FROM contact_events c WHERE {eligible} AND NOT coalesce(void,false) GROUP BY customer_id)
        SELECT h.days AS id,h.days,count(*) FILTER(WHERE a.at+h.days*INTERVAL '1 day'<=getvariable('bi_observed_cutoff')) AS mature,
        count(*) FILTER(WHERE a.at+h.days*INTERVAL '1 day'<=getvariable('bi_observed_cutoff') AND EXISTS(SELECT 1 FROM s WHERE s.customer_id=a.customer_id AND
        coalesce(s.source_net,s.commercial_net)>0 AND s.day<=getvariable('bi_today')
        AND (s.occurred_at IS NULL OR s.occurred_at<=getvariable('bi_observed_cutoff')) AND
        CASE WHEN s.occurred_at IS NOT NULL THEN s.occurred_at>a.at AND s.occurred_at<=a.at+h.days*INTERVAL '1 day' ELSE s.day>timezone(getvariable('bi_timezone'),a.at)::DATE AND s.day<=timezone(getvariable('bi_timezone'),a.at+h.days*INTERVAL '1 day')::DATE END)) AS returned
        FROM (VALUES(30),(60),(90)) h(days) LEFT JOIN anchors a ON true GROUP BY h.days ORDER BY h.days""",
    )
    for row in horizons:
        row["rate"] = (
            Decimal(row["returned"]) / row["mature"] if row["mature"] else None
        )
    sellers = rows(
        con,
        f"""WITH contacts AS(SELECT seller_id,count(*) AS contacts,count(DISTINCT customer_id) AS customers FROM contact_events c WHERE {eligible} AND NOT coalesce(void,false) GROUP BY seller_id),
        sales AS(SELECT seller_id,count(*) AS orders,count(DISTINCT customer_id) AS buyers,sum(amount) AS amount FROM credited_sales GROUP BY seller_id)
        SELECT c.seller_id AS id,coalesce(sellers_source.name,'Não informado') AS seller,c.contacts,c.customers,coalesce(s.orders,0) AS orders,coalesce(s.buyers,0) AS buyers,s.amount
        FROM contacts c LEFT JOIN sales s ON s.seller_id=c.seller_id LEFT JOIN sellers_source ON sellers_source.external_id=c.seller_id ORDER BY c.contacts DESC,c.seller_id""",
    )
    return report(
        [
            metric("contacts", "Abordagens no período", summary["contacts"], "integer"),
            metric(
                "contacted-customers",
                "Clientes abordados",
                summary["customers"],
                "integer",
            ),
            metric(
                "observed-buyers",
                "Clientes com retorno observado",
                credited["customers"],
                "integer",
            ),
            metric(
                "associated-sales",
                "Vendas posteriores associadas",
                credited["amount"],
                "money",
                "Cada pedido se associa à última abordagem elegível nos 30 dias anteriores; não demonstra causalidade.",
            ),
        ],
        tables=[
            table(
                "return-horizons",
                "Retorno às compras: coortes maduras",
                [
                    column("days", "Janela (dias)", "integer"),
                    column("mature", "Clientes com janela completa", "integer"),
                    column("returned", "Retornaram", "integer"),
                    column("rate", "Retorno observado", "percent"),
                ],
                horizons,
            ),
            table(
                "contact-results-sellers",
                "Resultados por responsável",
                [
                    column("seller", "Responsável"),
                    column("contacts", "Abordagens", "integer"),
                    column("customers", "Clientes", "integer"),
                    column("buyers", "Retornaram", "integer"),
                    column("orders", "Pedidos associados", "integer"),
                    column("amount", "Valor associado", "money"),
                ],
                sellers,
            ),
        ],
        notes=[
            "Resultados são associação temporal observada, sem promessa de conversão nem atribuição causal.",
            "Coortes ainda sem janela de 30/60/90 dias completa não compõem a taxa madura.",
            "Datas de venda sem horário só contam após o dia da abordagem; cada pedido recebe uma única associação.",
        ],
    )


def customers(con, request, meta):
    live_tables(con, request)
    if request.customer_view == "results":
        result = results(con, request, meta)
        result["layout"] = "relationships"
        result["customer_view"] = "results"
        result["sellers"] = rows(
            con,
            "SELECT external_id AS id,name,active FROM sellers_source ORDER BY name",
        )
        return result
    con.execute(
        "CREATE TEMP TABLE relationship_base AS " + BASE + "SELECT * FROM contactable"
    )
    base_sql = "WITH contactable AS(SELECT * FROM relationship_base) "
    seller_filter = "(?='' OR assigned_seller_id=?)"
    channel_filter = "(?='all' OR (?='whatsapp' AND whatsapp_consent AND has_phone) OR (?='email' AND email_consent AND has_email) OR (?='phone' AND has_phone))"
    params = [
        request.customer_seller,
        request.customer_seller,
        request.customer_channel,
        request.customer_channel,
        request.customer_channel,
        request.customer_channel,
    ]
    scoped = f"({seller_filter}) AND ({channel_filter})"
    summary = one(
        con,
        base_sql
        + f"""SELECT count(*) AS customers,count(*) FILTER(WHERE {ELIGIBLE}) AS queue,
        count(*) FILTER(WHERE pause_reason IN ('Pausa após abordagem','Aguardar próxima ação')) AS paused,
        count(*) FILTER(WHERE next_at<=getvariable('bi_actual_now') AND NOT opt_out AND NOT invalid) AS overdue,
        count(*) FILTER(WHERE visits>=2) AS repeat FROM contactable WHERE {scoped}""",
        params,
    )
    identity = (
        "name"
        if request.customer_identity
        else "'Cliente '||left(sha256(customer_id||getvariable('bi_source')),8)"
    )
    selected = (
        ELIGIBLE
        if request.customer_view == "queue"
        else "next_at IS NOT NULL AND NOT opt_out AND NOT invalid"
        if request.customer_view == "agenda"
        else "true"
    )
    select_identity = (
        ",party_id,document,emails,phones" if request.customer_identity else ""
    )
    items = rows(
        con,
        base_sql
        + f"""SELECT sha256(customer_id||getvariable('bi_source')) AS id,customer_id AS customer_ref,{identity} AS customer,
        first_purchase,last_purchase,orders,visits,adjusted_spend AS spend,spend AS relationship_spend,spend_12m,recency_days,interval_days,intervals,last_seller,
        relationship_ticket,ticket,assigned_seller_id,assigned_seller,assignment_reason,previous_seller,purchase_profile,situation,
        sample,cohort_returns,return_rate,potential,priority,whatsapp_consent,email_consent,has_phone,has_email,
        timezone('UTC',last_at) AS last_at,timezone('UTC',next_at) AS next_at,next_action,pause_reason,contact_id,event_id,outcome,agreed
        {select_identity} FROM contactable WHERE {scoped} AND ({selected})
        {"AND contains(lower(concat_ws(' ',name,customer_id,document,phone_text,email_text)),lower(?))" if request.customer_identity else ""}
        ORDER BY {"next_at ASC NULLS LAST," if request.customer_view == "agenda" else ""}priority DESC NULLS LAST,last_purchase,customer_id LIMIT ? OFFSET ?""",
        [
            *params,
            *([request.search] if request.customer_identity else []),
            request.limit + 1,
            request.offset,
        ],
    )
    iso_times(items, "last_at", "next_at")
    for item in items:
        item["ticket"] = (
            item["spend"] / item["orders"]
            if item["spend"] is not None and item["orders"]
            else None
        )
        item["relationship_ticket"] = (
            item["relationship_spend"] / item["orders"]
            if item["relationship_spend"] is not None and item["orders"]
            else None
        )
        item["interval_source"] = (
            "Individual"
            if item["intervals"] >= 2
            else "Individual — uma observação"
            if item["intervals"] == 1
            else "Mediana da base"
        )
        for key in ("priority", "potential", "relationship_ticket", "ticket"):
            if item[key] is not None:
                item[key] = Decimal(str(item[key]))
        if request.customer_identity:
            item["emails"] = (
                json.loads(item["emails"])
                if isinstance(item["emails"], str)
                else item["emails"]
            )
            item["phones"] = (
                json.loads(item["phones"])
                if isinstance(item["phones"], str)
                else item["phones"]
            )
    columns = [
        column("customer", "Cliente"),
        column("assigned_seller", "Responsável"),
        column("situation", "Situação"),
        column("recency_days", "Recência (dias)", "integer"),
        column("visits", "Dias com compra", "integer"),
        column("relationship_ticket", "Ticket histórico", "money"),
        column("return_rate", "Retorno histórico 30d", "percent"),
        column("priority", "Índice de prioridade", "money"),
        column("last_at", "Última abordagem", "datetime"),
        column("next_at", "Próxima ação", "datetime"),
    ]
    owners = rows(
        con,
        base_sql
        + """SELECT coalesce(assigned_seller_id,'unassigned') AS id,coalesce(assigned_seller,'Sem responsável ativo') AS seller,
        count(*) AS customers,count(*) FILTER(WHERE assignment_reason='Último responsável ativo') AS retained,
        count(*) FILTER(WHERE assignment_reason='Redistribuição estável') AS reassigned,
        count(*) FILTER(WHERE situation IN ('Janela de recorrência','Estimular segunda visita','Reativação cuidadosa') AND whatsapp_consent AND has_phone) AS whatsapp
        FROM contactable GROUP BY assigned_seller_id,assigned_seller ORDER BY seller""",
    )
    history = []
    if request.customer_view == "history":
        history = rows(
            con,
            """SELECT e.event_id AS id,e.contact_id,e.customer_id AS customer_ref,p.name AS customer,e.party_id,e.seller_id,sellers_source.name AS seller,
        e.channel,e.outcome,e.next_action,e.note,e.reason,e.void,e.agreed,
        timezone('UTC',e.at) AS at,timezone('UTC',e.next_at) AS next_at,timezone('UTC',e.recorded_at) AS recorded_at,e.author
        FROM contact_events e LEFT JOIN parties p ON p.external_id=e.customer_id LEFT JOIN sellers_source ON sellers_source.external_id=e.seller_id
        WHERE timezone(getvariable('bi_timezone'),e.at)::DATE BETWEEN getvariable('bi_start') AND getvariable('bi_end')
        AND (?='' OR e.seller_id=?) ORDER BY e.at DESC,e.recorded_at DESC,e.event_id LIMIT ? OFFSET ?""",
            [
                request.customer_seller,
                request.customer_seller,
                request.limit + 1,
                request.offset,
            ],
        )
        iso_times(history, "at", "next_at", "recorded_at")
    primary = table("customers", "Clientes e prioridades", [*columns], items, request)
    if request.customer_view == "history":
        primary = table(
            "contact-history",
            "Histórico compartilhado",
            [
                column("at", "Quando", "datetime"),
                column("customer", "Cliente"),
                column("seller", "Responsável"),
                column("channel", "Canal"),
                column("outcome", "Resultado"),
                column("next_action", "Próxima ação"),
                column("note", "Observação"),
                column("void", "Anulado", "boolean"),
            ],
            history,
            request,
        )
    result = report(
        [
            metric(
                "queue",
                "Liberados para contato",
                summary["queue"],
                "integer",
                "Histórico conhecido, canal/responsável selecionados e pausas vigentes.",
            ),
            metric(
                "paused",
                "Em pausa ou agendados",
                summary["paused"],
                "integer",
                "Pausas compartilhadas da equipe, atualizadas em cada consulta.",
            ),
            metric(
                "overdue-actions",
                "Próximas ações vencidas",
                summary["overdue"],
                "integer",
                "Próximas ações anteriores ao horário atual da loja.",
            ),
            metric(
                "recorded-contacts",
                "Abordagens registradas",
                request.contact_total,
                "integer",
                "Todos os registros ativos desta loja e origem, inclusive fora do período.",
            ),
        ],
        tables=[
            primary,
            table(
                "relationship-owners",
                "Responsáveis pela base",
                [
                    column("seller", "Responsável"),
                    column("customers", "Clientes atribuídos", "integer"),
                    column("retained", "Mantidos com o último ativo", "integer"),
                    column("reassigned", "Redistribuídos", "integer"),
                    column("whatsapp", "WhatsApp elegível", "integer"),
                ],
                owners,
            ),
        ],
        notes=[
            "Dias com compra, intervalos medianos e retorno histórico usam todo o histórico conhecido, não só os dois meses detalhados.",
            "Retorno histórico de 30 dias é uma taxa de coorte suavizada com prior global e amostra explícita; não é probabilidade calibrada nem efeito de campanha.",
            "Prioridade compara ticket, retorno histórico e momento de recompra. Consentimento, pausa comum, opt-out e próximas ações limitam a fila.",
            "Responsável ativo da última compra é preservado; redistribuição usa uma escolha estável e auditável entre responsáveis ativos.",
            "Registrar uma abordagem não envia mensagens. Compra relatada fica separada de retorno observado nas vendas do ERP.",
        ],
    )
    result.update(
        layout="relationships",
        customer_view=request.customer_view,
        sellers=rows(
            con,
            "SELECT external_id AS id,name,active FROM sellers_source ORDER BY name",
        ),
        base_count=one(con, "SELECT count(*) AS count FROM relationship_base")["count"],
    )
    reference = one(
        con,
        "SELECT getvariable('bi_today') AS calculation_date,max(day) AS latest_sale,count(*) AS orders FROM s",
    )
    result["tables"].append(
        table(
            "relationship-reference",
            "Atualização e referência",
            [
                column("calculation_date", "Data do cálculo", "date"),
                column("latest_sale", "Última venda disponível", "date"),
                column("orders", "Pedidos não cancelados", "integer"),
            ],
            [reference],
        )
    )
    situations = rows(
        con,
        """SELECT situation AS id,situation,count(*) AS customers,
        count(*) FILTER(WHERE has_phone) AS phone,count(*) FILTER(WHERE has_email) AS email,
        count(*) FILTER(WHERE whatsapp_consent) AS whatsapp
        FROM relationship_base GROUP BY situation ORDER BY situation""",
    )
    result["tables"].append(
        table(
            "relationship-situations",
            "Base de compras e situações",
            [
                column("situation", "Situação"),
                column("customers", "Clientes", "integer"),
                column("phone", "Com telefone", "integer"),
                column("email", "Com email", "integer"),
                column("whatsapp", "WhatsApp autorizado", "integer"),
            ],
            situations,
        )
    )
    return result
