"""Store-scoped simulations and immutable, idempotent local purchase drafts."""

import csv
import hashlib
import io
import json
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from ..auth import identity, store_access
from ..bi.api import private, sources
from ..catalog_configuration import catalog_rules
from ..db import Record, Store, now, tenant_session, uid
from ..operations import audit
from .forecast import forecast, monthly_history
from .inputs import Draft, Scenario
from .selection import candidates, review_lines, valid_sku
from .source import available_sources, load_evidence, load_products, source_context
from .stock import inventory
from .taxonomy import collection

router = APIRouter(prefix="/api/v1/stores/{store_id}/seasonal")
DRAFT_KIND = "seasonal_purchase_draft"


def permit(response, claims, store_id, write=False):
    access, grants = store_access(claims, store_id)
    if "seasonal:read" not in grants or (write and "seasonal:write" not in grants):
        raise HTTPException(403, "Sem permissão para planejar compras nesta loja.")
    private(response)
    return access


@router.get("/sources")
def catalog_sources(store_id: str, response: Response, claims=Depends(identity)):
    access = permit(response, claims, store_id)
    with tenant_session(access) as db:
        policy = catalog_rules(db, db.get(Store, store_id)).seasonal
        return {"sources": available_sources(db, access), "families": policy.families}


@router.get("/collections")
def catalog_collections(
    store_id: str, connection: str, response: Response, claims=Depends(identity)
):
    access = permit(response, claims, store_id)
    with tenant_session(access) as db:
        source = next(
            (item for item in sources(db, access) if item.id == connection), None
        )
        if not source:
            raise HTTPException(404, "Origem indisponível para a loja.")
        params, *_ = source_context(db, access, source)
        policy = catalog_rules(db, db.get(Store, store_id)).seasonal
        labels = {item.raw_collection for item in load_products(db, params, policy).values() if item.raw_collection}
        return {
            "labels": [
                {"raw": raw, "family": family, "year": year}
                for raw in sorted(labels)
                for family, year in (collection(raw, policy),)
            ]
        }


def digest(payload):
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def calculate(access, scenario):
    with tenant_session(access, repeatable_read=True) as db:
        db.execute(text("SET LOCAL statement_timeout = '12s'"))
        store = db.get(Store, access.store_id)
        policy = catalog_rules(db, store).seasonal
        if not policy.collection_fields:
            raise HTTPException(422, "Configure os campos de coleção do catálogo desta loja.")
        try:
            scenario.context.bind_taxonomy(policy)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        evidence = load_evidence(db, access, scenario.context)
        store_ref = {"id": store.id, "name": store.name}
    context, assumptions = scenario.context, scenario.assumptions
    baseline, used, summary = forecast(evidence, context, assumptions)
    grades, stock = inventory(evidence, context, assumptions, baseline, used)
    plan = jsonable_encoder(
        {
            "store": store_ref,
            "scenario": scenario.model_dump(mode="json"),
            "classification_source": policy.classification_source,
            "forecast": summary,
            "inventory": stock,
            "grades": grades,
            "history": monthly_history(evidence, context),
            "selection": candidates(
                evidence, context, assumptions, scenario.candidates, used, grades
            ),
        }
    )
    return {**plan, "fingerprint": digest(plan)}


@router.post("/preview")
def preview(
    store_id: str, request: Scenario, response: Response, claims=Depends(identity)
):
    return calculate(permit(response, claims, store_id), request)


def draft_query(access):
    return (
        Record.tenant_id == access.tenant_id,
        Record.store_id == access.store_id,
        Record.kind == DRAFT_KIND,
    )


def find_draft(db, access, key):
    return db.scalar(
        select(Record).where(*draft_query(access), Record.source_id == str(key))
    )


def draft_view(record):
    return {key: value for key, value in record.data.items() if key != "request_digest"}


@router.get("/drafts")
def drafts(store_id: str, response: Response, claims=Depends(identity)):
    access = permit(response, claims, store_id)
    with tenant_session(access) as db:
        return {
            "drafts": db.scalars(
                select(Record.data["summary"])
                .where(*draft_query(access))
                .order_by(Record.updated_at.desc(), Record.id)
                .limit(100)
            ).all()
        }


@router.get("/drafts/{key}")
def draft(store_id: str, key: UUID, response: Response, claims=Depends(identity)):
    access = permit(response, claims, store_id)
    with tenant_session(access) as db:
        record = find_draft(db, access, key)
        if not record:
            raise HTTPException(404, "Rascunho indisponível para a loja.")
        return draft_view(record)


@router.post("/drafts")
def save(store_id: str, request: Draft, response: Response, claims=Depends(identity)):
    access = permit(response, claims, store_id, write=True)
    key = str(request.key)
    request_digest = digest(request.model_dump(mode="json"))

    def existing(record):
        if record.data["request_digest"] != request_digest:
            raise HTTPException(409, "Este identificador já pertence a outro rascunho.")
        return draft_view(record)

    with tenant_session(access) as db:
        if record := find_draft(db, access, key):
            return existing(record)
    plan = calculate(access, request.scenario)
    if plan["fingerprint"] != request.fingerprint:
        raise HTTPException(
            409, "As evidências da simulação mudaram. Calcule de novo antes de salvar."
        )
    lines, totals = review_lines(
        plan, request.quantities, request.scenario.assumptions.budget
    )
    stamp = now()
    summary = {
        "key": key,
        "title": request.title,
        "created_at": stamp.isoformat(),
        "as_of": request.scenario.context.as_of.isoformat(),
        "season": request.scenario.context.season,
        **totals,
    }
    data = {
        "summary": summary,
        "plan": plan,
        "lines": lines,
        "request_digest": request_digest,
    }
    with tenant_session(access, write=True) as db:
        inserted = db.execute(
            insert(Record)
            .values(
                id=uid(),
                tenant_id=access.tenant_id,
                store_id=access.store_id,
                kind=DRAFT_KIND,
                source_id=key,
                data=data,
                updated_at=stamp,
            )
            .on_conflict_do_nothing(
                index_elements=("tenant_id", "store_id", "kind", "source_id")
            )
            .returning(Record.id)
        ).scalar_one_or_none()
        record = find_draft(db, access, key)
        if inserted:
            audit(
                db,
                access,
                "seasonal_purchase_draft_saved",
                {
                    "draft": key,
                    "season": summary["season"],
                    "units": totals["units"],
                },
                key=f"seasonal-draft:{access.store_id}:{key}",
            )
        return existing(record)


@router.get("/drafts/{key}/export")
def export(store_id: str, key: UUID, response: Response, claims=Depends(identity)):
    saved = draft(store_id, key, response, claims)
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=";")
    writer.writerow(("Produto", "Quantidade", "Unidade"))
    for line in saved["lines"]:
        sku, measure = line["sku"], line["grade"][-1]
        if not valid_sku(sku) or not valid_sku(measure):
            raise HTTPException(
                422, "Um código ou unidade não é seguro para abrir em planilha."
            )
        writer.writerow((sku, line["quantity"], measure))
    return {"filename": f"pedido-{key}.csv", "csv": output.getvalue()}
