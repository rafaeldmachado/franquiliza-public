"""Shared, append-only contact history with a live projection for queue decisions."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select, text

from ..auth import identity, store_access
from ..db import Connection, Event, Record, Store, tenant_session, now, uid
from ..erp_models import SourceRecord

router = APIRouter(prefix="/api/v1/stores/{store_id}/bi/customers")
CHANNELS = {
    "whatsapp": "WhatsApp",
    "phone": "Telefone",
    "email": "Email",
    "in_person": "Presencial",
}
OUTCOMES = {
    "no_response": "Sem resposta",
    "not_now": "Sem interesse agora",
    "interested": "Interesse / pediu opções",
    "callback": "Retorno combinado",
    "purchase_reported": "Compra relatada — conferir no ERP",
    "opt_out": "Não deseja contato",
    "invalid_contact": "Contato inválido",
    "consent_restored": "Autorizou retomar contato",
}


def access_for(claims, store_id, write=False):
    access, grants = store_access(claims, store_id)
    required = {"bi_customers:read", "bi_customer_identity:read"}
    if write:
        required.add("bi_customers:write")
    if not required <= grants:
        raise HTTPException(403, "Sem permissão para o histórico de relacionamento")
    return access, grants


def states_for_report(db, access, connection_id):
    records = db.scalars(
        select(Record)
        .where(
            Record.tenant_id == access.tenant_id,
            Record.store_id == access.store_id,
            Record.kind == "crm_customer_state",
            Record.data["connection_id"].as_string() == connection_id,
        )
        .limit(10001)
    ).all()
    if len(records) > 10000:
        raise HTTPException(
            503, "A base de relacionamento precisa de revisão antes de liberar contatos"
        )
    return [
        {
            key: value
            for key, value in row.data.items()
            if key
            in {
                "customer_id",
                "last_at",
                "next_at",
                "next_action",
                "outcome",
                "agreed",
                "opt_out",
                "invalid",
                "contact_id",
                "event_id",
                "seller_id",
            }
        }
        for row in records
    ]


def events_for_report(db, access, connection_id, start, end, include_revisions=False):
    query = select(Event).where(
        Event.tenant_id == access.tenant_id,
        Event.store_id == access.store_id,
        Event.kind == "crm.contact",
        Event.data["connection_id"].as_string() == connection_id,
    )
    # Current projections prevent corrected/voided contacts from being credited twice.
    records = db.scalars(
        select(Record)
        .where(
            Record.tenant_id == access.tenant_id,
            Record.store_id == access.store_id,
            Record.kind == "crm_contact",
            Record.data["connection_id"].as_string() == connection_id,
        )
        .limit(50001)
    ).all()
    if len(records) > 50000:
        raise HTTPException(
            503,
            "Histórico acima do limite de consulta; reduza a base antes de continuar",
        )
    ids = {row.data["event_id"] for row in records}
    events = db.scalars(
        query.order_by(Event.created_at.desc(), Event.id).limit(50001)
    ).all()
    if len(events) > 50000:
        raise HTTPException(
            503, "Histórico acima do limite de consulta; revise a retenção operacional"
        )
    result = []
    for event in events:
        data = event.data
        day = (
            datetime.fromisoformat(data["at"])
            .astimezone(ZoneInfo(db.get(Store, access.store_id).timezone))
            .date()
        )
        if not start - timedelta(days=30) <= day <= end:
            continue
        if not include_revisions and (event.id not in ids or data.get("void")):
            continue
        result.append(
            {
                **{
                    key: value
                    for key, value in data.items()
                    if key not in {"fingerprint", "actor"}
                },
                "event_id": event.id,
                "recorded_at": event.created_at.isoformat(),
                "author": data.get("author", "Equipe"),
            }
        )
    if len(result) > 5000:
        raise HTTPException(
            422, "Reduza o período: há mais de 5.000 abordagens nesta consulta"
        )
    return result


class ContactInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    connection_id: str = Field(min_length=1, max_length=200)
    party_id: str = Field(min_length=1, max_length=200)
    seller_id: str = Field(min_length=1, max_length=200)
    at: datetime
    channel: Literal["whatsapp", "phone", "email", "in_person"]
    outcome: Literal[
        "no_response",
        "not_now",
        "interested",
        "callback",
        "purchase_reported",
        "opt_out",
        "invalid_contact",
        "consent_restored",
    ]
    next_action: str = Field(min_length=2, max_length=500)
    next_at: datetime | None = None
    agreed: bool = False
    note: str = Field(default="", max_length=2000)
    previous_event_id: str | None = Field(default=None, max_length=200)
    void: bool = False
    reason: str = Field(default="", max_length=500)

    @model_validator(mode="after")
    def dates(self):
        if self.at.tzinfo is None or (self.next_at and self.next_at.tzinfo is None):
            raise ValueError("Informe datas com fuso horário")
        if self.at < datetime(
            2020, 1, 1, tzinfo=timezone.utc
        ) or self.at > now() + timedelta(minutes=1):
            raise ValueError("Data da abordagem inválida ou futura")
        if self.next_at and self.next_at < self.at:
            raise ValueError("A próxima ação não pode anteceder a abordagem")
        if (self.outcome == "callback" or self.agreed) and not self.next_at:
            raise ValueError("Informe a data do retorno combinado")
        if self.void and len(self.reason) < 3:
            raise ValueError("Informe o motivo da anulação")
        if self.outcome == "consent_restored" and len(self.note) < 3:
            raise ValueError("Registre como a autorização foi obtida")
        return self


def save_contact(store_id, value, claims, idempotency_key, contact_id=None):
    access, grants = access_for(claims, store_id, write=True)
    from ..main import lock_store

    fingerprint = hashlib.sha256(
        json.dumps(
            {"contact_id": contact_id, **value.model_dump(mode="json")}, sort_keys=True
        ).encode()
    ).hexdigest()
    with tenant_session(access, write=True) as db:
        lock_store(db, access)
        previous = db.scalar(
            select(Event).where(
                Event.tenant_id == access.tenant_id,
                Event.idempotency_key == idempotency_key,
            )
        )
        if previous:
            if (
                previous.store_id != store_id
                or previous.kind != "crm.contact"
                or previous.data.get("fingerprint") != fingerprint
            ):
                raise HTTPException(
                    409, "Chave de operação já utilizada com outros dados"
                )
            return {"contact_id": previous.data["contact_id"], "event_id": previous.id}
        connection = db.scalar(
            select(Connection).where(
                Connection.id == value.connection_id,
                Connection.tenant_id == access.tenant_id,
                Connection.store_id == store_id,
            )
        )
        current = None
        if contact_id:
            current = db.scalar(
                select(Record).where(
                    Record.tenant_id == access.tenant_id,
                    Record.store_id == store_id,
                    Record.kind == "crm_contact",
                    Record.source_id == f"{value.connection_id}:{contact_id}",
                )
            )
            if not current:
                raise HTTPException(404, "Abordagem não encontrada")
        previous_customer = (
            current.data["customer_id"]
            if current and current.data["party_id"] == value.party_id
            else None
        )
        party = db.execute(
            text("""
            SELECT id, external_id, attributes, name FROM erp_visible_parties
            WHERE tenant_id=:tenant AND store_id=:store AND connection_id=:connection
                AND resource='parties' AND (id=:party OR external_id=:previous_customer)
            ORDER BY (id=:party) DESC LIMIT 1
        """),
            {
                "tenant": access.tenant_id,
                "store": store_id,
                "connection": value.connection_id,
                "party": value.party_id,
                "previous_customer": previous_customer,
            },
        ).first()
        seller = db.scalar(
            select(SourceRecord).where(
                SourceRecord.tenant_id == access.tenant_id,
                SourceRecord.store_id == store_id,
                SourceRecord.connection_id == value.connection_id,
                SourceRecord.resource == "sellers",
                SourceRecord.external_id == value.seller_id,
                SourceRecord.mapping_error.is_(None),
            )
        )
        if not connection or not party or not seller:
            raise HTTPException(
                404, "Cliente, responsável ou origem não encontrado nesta loja"
            )
        if party.attributes.get("deleted") or "divers" in party.name.lower():
            raise HTTPException(422, "Selecione um cliente identificado e ativo")
        if "bi_sales:self" in grants and "bi_sales:read" not in grants:
            links = db.scalars(
                select(Record).where(
                    Record.tenant_id == access.tenant_id,
                    Record.store_id == store_id,
                    Record.kind == "erp_identity_link",
                )
            ).all()
            if not any(
                link.data.get("subject") == access.subject
                and link.data.get("connection_id") == connection.id
                and link.data.get("resource") == "sellers"
                and str(link.data.get("external_id")) == value.seller_id
                and link.source_id == f"{connection.id}:sellers:{value.seller_id}"
                for link in links
            ):
                raise HTTPException(
                    403, "A abordagem deve usar seu representante vinculado"
                )
        customer = party.external_id
        if current:
            if current.data["event_id"] != value.previous_event_id:
                raise HTTPException(
                    409, "Esta abordagem foi alterada; atualize antes de corrigir"
                )
            if current.data["customer_id"] != customer:
                raise HTTPException(
                    409, "A correção não pode trocar o cliente da abordagem"
                )
        elif value.previous_event_id or value.void:
            raise HTTPException(
                422, "Uma nova abordagem não pode corrigir ou anular outra"
            )
        state = db.scalar(
            select(Record).where(
                Record.tenant_id == access.tenant_id,
                Record.store_id == store_id,
                Record.kind == "crm_customer_state",
                Record.source_id == f"{connection.id}:{customer}",
            )
        )
        exceptional = (
            value.outcome in {"opt_out", "invalid_contact", "consent_restored"}
            or value.void
        )
        if not current and not exceptional:
            if state and state.data.get("opt_out"):
                raise HTTPException(
                    409,
                    "Cliente não deseja contato; registre nova autorização antes de continuar",
                )
            if (
                value.channel == "whatsapp"
                and party.attributes.get("whatsapp_consent") is not True
            ):
                raise HTTPException(409, "Não há autorização importada para WhatsApp")
            if (
                value.channel == "email"
                and party.attributes.get("email_consent") is not True
            ):
                raise HTTPException(409, "Não há autorização importada para email")
        contact_id = contact_id or uid()
        event_id = uid()
        data = {
            **value.model_dump(mode="json"),
            "contact_id": contact_id,
            "party_id": party.id,
            "customer_id": customer,
            "event_id": event_id,
            "fingerprint": fingerprint,
            "author": claims.get("name", "Equipe"),
            "actor": access.subject,
            "recorded_at": now().isoformat(),
        }
        event = Event(
            id=event_id,
            tenant_id=access.tenant_id,
            store_id=store_id,
            subject=access.subject,
            kind="crm.contact",
            data=data,
            idempotency_key=idempotency_key,
        )
        db.add(event)
        if current is None:
            current = Record(
                tenant_id=access.tenant_id,
                store_id=store_id,
                kind="crm_contact",
                source_id=f"{connection.id}:{contact_id}",
                data=data,
            )
            db.add(current)
        else:
            current.data = data
            current.updated_at = now()
        db.flush()
        contacts = db.scalars(
            select(Record).where(
                Record.tenant_id == access.tenant_id,
                Record.store_id == store_id,
                Record.kind == "crm_contact",
                Record.data["connection_id"].as_string() == connection.id,
                Record.data["customer_id"].as_string() == customer,
            )
        ).all()
        contacts = sorted(
            [row.data for row in contacts if not row.data.get("void")],
            key=lambda row: (
                datetime.fromisoformat(row["at"]),
                row["recorded_at"],
                row["contact_id"],
            ),
        )
        opt_out = False
        invalid = False
        for row in contacts:
            if row["outcome"] == "opt_out":
                opt_out = True
            if row["outcome"] == "consent_restored":
                opt_out = False
            if row["outcome"] == "invalid_contact":
                invalid = True
            elif row["outcome"] != "opt_out":
                invalid = False
        last = contacts[-1] if contacts else {}
        projection = {
            "connection_id": connection.id,
            "customer_id": customer,
            "last_at": last.get("at"),
            "next_at": last.get("next_at"),
            "next_action": last.get("next_action"),
            "outcome": last.get("outcome"),
            "agreed": last.get("agreed", False),
            "opt_out": opt_out,
            "invalid": invalid,
            "contact_id": last.get("contact_id"),
            "event_id": last.get("event_id"),
            "seller_id": last.get("seller_id"),
        }
        if state is None:
            db.add(
                Record(
                    tenant_id=access.tenant_id,
                    store_id=store_id,
                    kind="crm_customer_state",
                    source_id=f"{connection.id}:{customer}",
                    data=projection,
                )
            )
        else:
            state.data = projection
            state.updated_at = now()
    return {"contact_id": contact_id, "event_id": event_id}


@router.post("/contacts")
def create_contact(
    store_id: str,
    value: ContactInput,
    claims=Depends(identity),
    idempotency_key: str = Header(min_length=8, max_length=100),
):
    return save_contact(store_id, value, claims, idempotency_key)


@router.post("/contacts/{contact_id}/revisions")
def revise_contact(
    store_id: str,
    contact_id: UUID,
    value: ContactInput,
    claims=Depends(identity),
    idempotency_key: str = Header(min_length=8, max_length=100),
):
    return save_contact(store_id, value, claims, idempotency_key, str(contact_id))
