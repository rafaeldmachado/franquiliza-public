"""Scoped candidate and capacity queries for the CRM action queue."""

from collections import defaultdict
from datetime import timedelta

from sqlalchemy import text

from .crm_customers import (
    DIRECTORY_SCOPE,
    PLAN_PURCHASE_STATS,
    bind_scope,
    portfolio_scope,
)

PLAN_BATCH = 64
CURSOR_BATCH = 256

CUSTOMER_WORK = """
    , latest_conversations AS MATERIALIZED (
        SELECT DISTINCT ON (customer_id) customer_id,id,last_inbound,last_reply
        FROM crm_conversations
        WHERE tenant_id=:tenant AND store_id=:store AND customer_id IS NOT NULL
          AND assignee=ANY(:team)
        ORDER BY customer_id,last_inbound DESC NULLS LAST,last_at DESC,id
    ), evidence AS (
        SELECT f.id, f.assignee, f.visits, f.interval_days, f.recency_days,
               coalesce(legacy.data,'{}') AS state,
               coalesce(action.data,'{}') AS action,
               c.id AS conversation_id, c.last_inbound, c.last_reply
        FROM filtered f
        LEFT JOIN records legacy ON legacy.tenant_id=:tenant AND legacy.store_id=:store
          AND legacy.kind='crm_customer_state' AND legacy.source_id=:source||':'||f.external_id
        LEFT JOIN records action ON action.tenant_id=:tenant AND action.store_id=:store
          AND action.kind='crm_action' AND action.source_id=f.id
        LEFT JOIN latest_conversations c ON c.customer_id=f.id
    ), dates AS (
        SELECT *,
            cast(nullif(action->>'completed_at','') AS timestamptz) AS completed,
            cast(nullif(action->>'deferred_until','') AS timestamptz) AS deferred,
            cast(nullif(action->>'follow_up','') AS timestamptz) AS follow_up,
            cast(nullif(state->>'next_at','') AS timestamptz) AS legacy_due
        FROM evidence
    ), work AS (
        SELECT *, CASE WHEN completed IS NULL OR follow_up>completed THEN follow_up END AS crm_due,
            CASE WHEN completed IS NULL OR legacy_due>completed THEN legacy_due END AS previous_due,
            coalesce(nullif(state->>'next_action',''),'Retorno combinado') AS legacy_reason
        FROM dates
    ), ranked AS (
        SELECT *, CASE
            WHEN last_inbound IS NOT NULL AND (last_reply IS NULL OR last_inbound>last_reply)
              AND (completed IS NULL OR last_inbound>completed) THEN 0
            WHEN least(crm_due,previous_due) IS NOT NULL THEN 1
            WHEN assignee=ANY(:promotional_subjects) AND recency_days>=greatest(14,coalesce(round(interval_days*0.8),45))
              AND (deferred IS NULL OR deferred<=:horizon)
              AND (completed IS NULL OR completed<=:local-interval '7 days')
              AND coalesce(state->>'invalid','false')<>'true'
              AND coalesce(state->>'opt_out','false')<>'true'
              AND coalesce(action->>'opt_out','false')<>'true' THEN 2
            END AS rank
        FROM work
    ), customer_work AS (
        SELECT id,CAST(NULL AS text) AS name,assignee,visits,state,action,conversation_id,rank,true AS resolved,
            greatest(deferred, CASE rank WHEN 0 THEN last_inbound
                WHEN 1 THEN least(crm_due,previous_due) ELSE :local END) AS due,
            CASE rank
                WHEN 0 THEN 'Mensagem recebida sem resposta'
                WHEN 1 THEN CASE WHEN previous_due IS NOT NULL AND
                    (crm_due IS NULL OR previous_due<crm_due OR
                     (previous_due=crm_due AND legacy_reason<'Retorno agendado no CRM'))
                    THEN legacy_reason ELSE 'Retorno agendado no CRM' END
                ELSE (CASE WHEN interval_days IS NULL THEN 'Oportunidade de segunda visita'
                        ELSE 'Janela de recompra' END) || ' · última compra há ' || recency_days || ' dias'
            END AS reason
        FROM ranked WHERE rank IS NOT NULL
    )
"""

UNLINKED_WORK = """
    SELECT c.id,coalesce(nullif(c.phone,''),'Contato do WhatsApp') AS name,
           c.assignee,0 AS visits,
           CAST('{}' AS json) AS state,CAST('{}' AS json) AS action,
           c.id AS conversation_id,0 AS rank,false AS resolved,
           coalesce(cast(nullif(action.data->>'deferred_until','') AS timestamptz), c.last_inbound) AS due,
           'Mensagem recebida sem resposta' AS reason
    FROM crm_conversations c
    LEFT JOIN records action ON action.tenant_id=:tenant AND action.store_id=:store
      AND action.kind='crm_action' AND action.source_id=c.id
    WHERE c.tenant_id=:tenant AND c.store_id=:store AND c.assignee=ANY(:team)
      AND c.customer_id IS NULL AND c.last_inbound IS NOT NULL
      AND (c.last_reply IS NULL OR c.last_inbound>c.last_reply)
      AND (nullif(action.data->>'completed_at','') IS NULL OR
           c.last_inbound>cast(nullif(action.data->>'completed_at','') AS timestamptz))
"""


def candidates(
    db, access, source, subjects, assignee, local, horizon, promotional_subjects
):
    selected = [assignee] if assignee else list(subjects)
    params = {
        "tenant": access.tenant_id,
        "store": access.store_id,
        "team": selected,
        "horizon": horizon,
        "local": local,
        "promotional_subjects": sorted(promotional_subjects),
    }
    scope, work = "", UNLINKED_WORK
    if source:
        today = local.date()
        params.update(
            bind_scope(access, source),
            today=today,
            assignee=assignee,
        )
        scope = portfolio_scope(plan=True) + PLAN_PURCHASE_STATS + CUSTOMER_WORK
        work += " UNION ALL SELECT * FROM customer_work"
    multiple_sellers = len(promotional_subjects) > 1
    promo_staff = (
        "ARRAY(SELECT DISTINCT assignee FROM queue_work WHERE rank=2)"
        if multiple_sellers
        else "CAST(:promotional_subjects AS text[])"
    )
    sql = (
        (scope + ", " if scope else "WITH ")
        + ("queue_work AS MATERIALIZED (" if multiple_sellers else "queue_work AS (")
        + "SELECT * FROM ("
        + work
        + f"""
        ) work WHERE rank=1 OR due<=:horizon)
        SELECT queue_work.*, {promo_staff} AS promo_staff
        FROM queue_work ORDER BY rank,due,visits DESC,id
    """
    )
    return db.execute(
        text(sql), params, execution_options={"yield_per": CURSOR_BATCH}
    ).mappings()


def plan_cards(db, access, source, ids):
    if not ids:
        return {}
    rows = db.execute(
        text(
            "SELECT id,name,jsonb_build_object('phones', attributes->'phones', "
            "'whatsapp_consent', attributes->'whatsapp_consent') AS attributes "
            "FROM crm_visible_customers WHERE id=ANY(:ids) AND " + DIRECTORY_SCOPE
        ),
        {**bind_scope(access, source), "ids": ids},
    ).mappings()
    return {row.id: row for row in rows}


def work_calendar(db, access, subjects, local):
    today = local.date()
    zone = local.tzinfo.key
    params = {
        "tenant": access.tenant_id,
        "store": access.store_id,
        "subjects": list(subjects),
        "zone": zone,
        "lower": today - timedelta(days=28),
        "upper": today + timedelta(days=7),
        "since": local - timedelta(days=29),
    }
    if not subjects:
        return {}, {}
    calendar = defaultdict(set)
    for subject, day in db.execute(
        text("""
        WITH shifts AS (
            SELECT data->>'subject' AS subject,cast(data->>'start' AS timestamptz) AS starts,
                   cast(data->>'end' AS timestamptz) AS ends
            FROM records WHERE tenant_id=:tenant AND store_id=:store AND kind='shift'
              AND data->>'subject'=ANY(:subjects) AND data->>'published'='true'
              AND coalesce(data->>'cancelled','false')<>'true'
        )
        SELECT DISTINCT subject,cast(day AS date)
        FROM shifts
        CROSS JOIN LATERAL generate_series(
            greatest(cast(:lower AS date),cast(starts AT TIME ZONE :zone AS date)),
            least(cast(:upper AS date)-1,cast((ends AT TIME ZONE :zone)-interval '1 microsecond' AS date)),
            interval '1 day'
        ) day
        WHERE starts<cast(:upper AS date)::timestamp AT TIME ZONE :zone
          AND ends>cast(:lower AS date)::timestamp AT TIME ZONE :zone
    """),
        params,
    ):
        calendar[subject].add(day)
    completed = defaultdict(dict)
    for subject, day, count in db.execute(
        text("""
        SELECT subject,cast(created_at AT TIME ZONE :zone AS date) AS day,count(DISTINCT data->>'customer_id')
        FROM events WHERE tenant_id=:tenant AND store_id=:store AND kind='crm.action_completed'
          AND subject=ANY(:subjects) AND created_at>=:since GROUP BY 1,2
    """),
        params,
    ):
        completed[subject][day] = count
    return calendar, completed
