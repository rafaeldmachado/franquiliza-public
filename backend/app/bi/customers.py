"""Known-history recurrence and reviewable, consent-aware relationship priorities."""

from .presentation import rows, one, metric, column, table, chart, report

IDENTIFIED = """customer_id IS NOT NULL
 AND upper(trim(coalesce(customer_name,''))) NOT IN ('','DIVERSOS')"""

CUSTOMERS = f"""WITH known AS (
 SELECT * FROM s WHERE day<=getvariable('bi_end') AND {IDENTIFIED}),
 visits AS (SELECT DISTINCT customer_id,day FROM known),
 gaps AS (SELECT customer_id,date_diff('day',lag(day) OVER(PARTITION BY customer_id ORDER BY day),day) AS gap FROM visits),
 intervals AS (SELECT customer_id,median(gap) FILTER(WHERE gap>0) AS interval_days,
 count(gap) FILTER(WHERE gap>0) AS intervals FROM gaps GROUP BY customer_id),
 global_interval AS (SELECT median(gap) FILTER(WHERE gap>0) AS interval_days FROM gaps),
 last_sellers AS (SELECT customer_id,string_agg(DISTINCT seller_name, ', ' ORDER BY seller_name) AS last_seller
 FROM known WHERE (customer_id,day) IN (SELECT customer_id,max(day) FROM known GROUP BY customer_id) GROUP BY customer_id),
 stats AS (SELECT customer_id,max(customer_name) AS name,min(day) AS first_purchase,max(day) AS last_purchase,
 count(*) AS orders,count(DISTINCT day) AS visits,
 CASE WHEN count(*) FILTER(WHERE revenue IS NULL)=0 THEN sum(revenue) END AS spend,
 count(*) FILTER(WHERE day BETWEEN getvariable('bi_start') AND getvariable('bi_end')) AS period_orders
 FROM known GROUP BY customer_id),
 profiles AS (SELECT stats.*,last_sellers.last_seller,date_diff('day',last_purchase,getvariable('bi_end')) AS recency_days,
 coalesce(intervals.interval_days,global_interval.interval_days) AS interval_days,
 coalesce(intervals.intervals,0) AS intervals,
 coalesce(parties.whatsapp_consent,false) AS whatsapp_consent,
 coalesce(parties.email_consent,false) AS email_consent,
 coalesce(parties.sms_consent,false) AS sms_consent
 FROM stats LEFT JOIN intervals USING(customer_id) LEFT JOIN last_sellers USING(customer_id) CROSS JOIN global_interval
 LEFT JOIN parties ON parties.external_id=stats.customer_id),
 classified AS (SELECT *,CASE
 WHEN NOT (whatsapp_consent OR email_consent OR sms_consent) THEN 'Revisar consentimento'
 WHEN recency_days<30 THEN 'Compra recente'
 WHEN visits=1 AND recency_days<60 THEN 'Aguardar primeira recompra'
 WHEN recency_days>greatest(180,2*coalesce(interval_days,90)) THEN 'Reativação cuidadosa'
 WHEN visits=1 THEN 'Estimular segunda visita'
 WHEN recency_days>=0.8*coalesce(interval_days,90) THEN 'Janela de recorrência'
 ELSE 'Antes do ritmo habitual' END AS situation,
 CASE WHEN whatsapp_consent OR email_consent OR sms_consent THEN
 least(3,recency_days/nullif(coalesce(interval_days,90),0)) * ln(1+orders) ELSE 0 END AS priority
 FROM profiles)
"""


def known_cohort(con, start, end):
    counts = one(
        con,
        f"""WITH buyers AS (
          SELECT customer_id,min(day) AS first_day,max(day) AS last_day
          FROM s WHERE day<=? AND {IDENTIFIED} GROUP BY customer_id
        ) SELECT count(*) FILTER(WHERE first_day<?) AS known,
          count(*) FILTER(WHERE first_day<? AND last_day>=?) AS returned,
          count(*) FILTER(WHERE first_day>=?) AS new FROM buyers""",
        [end, start, start, start, start],
    )
    counts["retention"] = (
        counts["returned"] / counts["known"] if counts["known"] else None
    )
    return counts


def cohort_returns_by_day(con, start, end):
    return rows(
        con,
        f"""WITH buyers AS (
          SELECT min(day) AS first_day, min(day) FILTER(WHERE day>=?) AS return_day
          FROM s WHERE day<=? AND {IDENTIFIED} GROUP BY customer_id
        ) SELECT return_day AS label, count(*) AS returned FROM buyers
        WHERE first_day<? AND return_day IS NOT NULL GROUP BY return_day ORDER BY return_day""",
        [start, end, start],
    )


def customers(con, request, meta):
    summary = one(
        con,
        CUSTOMERS
        + """SELECT count(*) FILTER(WHERE period_orders>0) AS active,
        count(*) FILTER(WHERE period_orders>0 AND first_purchase>=getvariable('bi_start')) AS new,
        count(*) FILTER(WHERE period_orders>0 AND first_purchase<getvariable('bi_start')) AS returning,
        count(*) FILTER(WHERE situation IN ('Janela de recorrência','Estimular segunda visita','Reativação cuidadosa')) AS review
        FROM classified""",
    )
    # Pseudonyms, not raw ERP identifiers, are the public row key. Identity is a
    # distinct permission and contact details are not part of dashboard responses.
    identity = (
        "name"
        if request.customer_identity
        else "'Cliente '||left(sha256(customer_id||getvariable('bi_source')),8)"
    )
    items = rows(
        con,
        CUSTOMERS
        + f"""SELECT sha256(customer_id||getvariable('bi_source')) AS id,
        {identity} AS customer,first_purchase,last_purchase,orders,visits,spend,
        recency_days,interval_days,intervals,last_seller,situation,priority,
        whatsapp_consent,email_consent,sms_consent
        FROM classified WHERE (period_orders>0 OR situation IN ('Janela de recorrência','Estimular segunda visita','Reativação cuidadosa'))
        {"AND contains(lower(name),lower(?))" if request.customer_identity else ""}
        ORDER BY priority DESC,last_purchase,id LIMIT ? OFFSET ?""",
        ([request.search] if request.customer_identity else [])
        + [request.limit + 1, request.offset],
    )
    for item in items:
        item["ticket"] = (
            item["spend"] / item["orders"]
            if item["spend"] is not None and item["orders"]
            else None
        )
        item["interval_source"] = (
            "Individual"
            if item["intervals"] >= 2
            else "Individual — uma observação"
            if item["intervals"] == 1
            else "Mediana da base"
        )
    cohort = rows(
        con,
        """WITH firsts AS (SELECT customer_id,min(day) AS first_day FROM s
        WHERE day<=getvariable('bi_end') AND customer_id IS NOT NULL
        AND upper(trim(coalesce(customer_name,''))) NOT IN ('','DIVERSOS') GROUP BY customer_id),
        sizes AS (SELECT date_trunc('month',first_day)::DATE AS cohort,count(*) AS size FROM firsts GROUP BY 1),
        active AS (SELECT DISTINCT f.customer_id,date_trunc('month',f.first_day)::DATE AS cohort,
        date_trunc('month',s.day)::DATE AS month FROM firsts f JOIN s ON s.customer_id=f.customer_id
        WHERE s.day<=getvariable('bi_end'))
        SELECT cohort::VARCHAR||':'||month::VARCHAR AS id,cohort,month,count(*) AS customers,
        max(size) AS cohort_size,count(*)::DECIMAL/nullif(max(size),0) AS retention
        FROM active JOIN sizes USING(cohort)
        WHERE month BETWEEN getvariable('bi_start') AND getvariable('bi_end')
        GROUP BY cohort,month ORDER BY cohort DESC,month DESC LIMIT 100""",
    )
    split = rows(
        con,
        """WITH firsts AS (SELECT customer_id,min(day) AS first_day FROM s
        WHERE day<=getvariable('bi_end') AND customer_id IS NOT NULL GROUP BY customer_id)
        SELECT date_trunc('month',s.day)::DATE AS label,
        count(DISTINCT s.customer_id) FILTER(WHERE f.first_day>=date_trunc('month',s.day)) AS new,
        count(DISTINCT s.customer_id) FILTER(WHERE f.first_day<date_trunc('month',s.day)) AS returning
        FROM s JOIN firsts f USING(customer_id)
        WHERE s.day BETWEEN getvariable('bi_start') AND getvariable('bi_end')
        AND upper(trim(coalesce(customer_name,''))) NOT IN ('','DIVERSOS') GROUP BY 1 ORDER BY 1""",
    )
    return report(
        [
            metric(
                "active",
                "Clientes compradores",
                summary["active"],
                "integer",
                "Clientes distintos com compra no período.",
            ),
            metric(
                "new",
                "Primeira compra no histórico",
                summary["new"],
                "integer",
                "Primeira compra conhecida; depende da extensão do histórico importado.",
            ),
            metric(
                "returning",
                "Clientes que retornaram",
                summary["returning"],
                "integer",
                "Já tinham compra anterior ao período.",
            ),
            metric(
                "review",
                "Oportunidades para revisar",
                summary["review"],
                "integer",
                "Priorização por ritmo de compra e consentimento; não é probabilidade de conversão.",
            ),
        ],
        [
            chart(
                "recurrence",
                "Novos e recorrentes por mês",
                split,
                [("new", "Primeira compra conhecida"), ("returning", "Recorrentes")],
                "integer",
            )
        ],
        [
            table(
                "customers",
                "Recorrência e prioridade de relacionamento",
                [
                    column("customer", "Cliente"),
                    column("situation", "Situação"),
                    column("last_seller", "Representantes na última visita"),
                    column("interval_source", "Base do intervalo"),
                    column("orders", "Pedidos", "integer"),
                    column("visits", "Dias com compra", "integer"),
                    column("last_purchase", "Última compra", "date"),
                    column("recency_days", "Recência (dias)", "number"),
                    column("interval_days", "Intervalo habitual (dias)", "number"),
                    column("spend", "Receita no histórico", "money"),
                    column("ticket", "Ticket no histórico", "money"),
                    column("whatsapp_consent", "WhatsApp autorizado", "boolean"),
                ],
                items,
                request,
                "Pedidos no mesmo dia contam como uma visita. Mediana individual dos intervalos; mediana da base quando não há repetição.",
            ),
            table(
                "cohorts",
                "Coortes da primeira compra conhecida",
                [
                    column("cohort", "Coorte", "date"),
                    column("month", "Mês observado", "date"),
                    column("customers", "Compradores", "integer"),
                    column("cohort_size", "Clientes da coorte", "integer"),
                    column("retention", "Retenção observada", "percent"),
                ],
                cohort,
            ),
        ],
        [
            "A identificação é sempre qualificada pela origem ERP; nomes iguais não unem clientes.",
            "Prioridade é uma regra operacional explicável. Campanhas, contatos recentes e alterações de consentimento devem ser revisados antes de abordar.",
            "Não são enviados contatos nem inferidos resultados de campanhas a partir de vendas isoladas.",
        ],
    )


def marketing(con, request, meta):
    summary = one(
        con,
        CUSTOMERS
        + """SELECT count(*) AS customers,
        count(*) FILTER(WHERE whatsapp_consent) AS whatsapp,
        count(*) FILTER(WHERE email_consent) AS email,
        count(*) FILTER(WHERE visits>=2) AS repeat,
        count(*) FILTER(WHERE recency_days>greatest(180,2*coalesce(interval_days,90))) AS dormant
        FROM classified""",
    )
    segments = rows(
        con,
        CUSTOMERS
        + """SELECT situation AS id,count(*) AS customers,
        count(*) FILTER(WHERE whatsapp_consent) AS whatsapp,count(*) FILTER(WHERE email_consent) AS email
        FROM classified GROUP BY situation ORDER BY customers DESC""",
    )
    return report(
        [
            metric(
                "known-base",
                "Base com compras conhecidas",
                summary["customers"],
                "integer",
            ),
            metric(
                "repeat",
                "Clientes com mais de uma visita",
                summary["repeat"],
                "integer",
            ),
            metric(
                "whatsapp",
                "Consentimento para WhatsApp",
                summary["whatsapp"],
                "integer",
                "Sinal importado; não comprova contato válido ou autorização atual no CRM.",
            ),
            metric("email", "Consentimento para email", summary["email"], "integer"),
            metric(
                "dormant",
                "Relacionamentos para reavaliar",
                summary["dormant"],
                "integer",
            ),
            metric(
                "conversion",
                "Conversão atribuída a campanhas",
                None,
                "percent",
                "Requer campanhas, exposições/visitas e atribuição; vendas sozinhas não fornecem esse indicador.",
            ),
        ],
        tables=[
            table(
                "segments",
                "Segmentos para planejamento",
                [
                    column("id", "Segmento"),
                    column("customers", "Clientes", "integer"),
                    column("whatsapp", "WhatsApp autorizado", "integer"),
                    column("email", "Email autorizado", "integer"),
                ],
                segments,
            )
        ],
        notes=[
            "CAC, ROAS e conversão de campanhas precisam de investimento e eventos de atribuição; não são inventados.",
            "Use a visão Clientes para revisar prioridades e o responsável antes de qualquer abordagem.",
        ],
    )
