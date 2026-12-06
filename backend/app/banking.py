"""Idempotent bank imports; no ERP connection, token, HTTP request or inferred reconciliation."""

from datetime import date, datetime, time, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo
from sqlalchemy import select, func, update
from .bank_models import (
    BankAccount,
    BankAccountAllocation,
    BankStatement,
    BankTransaction,
    BankBalanceObservation,
)
from .db import Store
from .integrations.mapping import stable_id
from .integrations.storage import digest, upsert


def allocate_account(db, tenant, store, account, fraction):
    # Serialize all attribution changes for this account, not just a store row.
    target = db.scalar(
        select(BankAccount)
        .where(BankAccount.id == account, BankAccount.tenant_id == tenant)
        .with_for_update()
    )
    if not target or not db.scalar(
        select(Store.id).where(Store.id == store, Store.tenant_id == tenant)
    ):
        raise ValueError("Bank account/store scope mismatch")
    fraction = Decimal(str(fraction))
    assigned = db.scalar(
        select(func.coalesce(func.sum(BankAccountAllocation.fraction), 0)).where(
            BankAccountAllocation.account_id == account,
            BankAccountAllocation.store_id != store,
        )
    )
    if fraction <= 0 or assigned + fraction > 1:
        raise ValueError("Bank allocation exceeds account ownership")
    upsert(
        db,
        BankAccountAllocation,
        [
            dict(
                id=stable_id(account, "store", store),
                tenant_id=tenant,
                store_id=store,
                account_id=account,
                fraction=fraction,
            )
        ],
    )


def import_statement(db, tenant, account, payload):
    target = db.scalar(
        select(BankAccount)
        .where(BankAccount.id == account, BankAccount.tenant_id == tenant)
        .with_for_update()
    )
    if not target:
        raise ValueError("Unknown scoped bank account")
    content_hash = digest(
        {key: value for key, value in payload.items() if key != "captured_at"}
    )
    statement_id = stable_id(account, "statement", content_hash)
    observed = datetime.fromisoformat(payload["captured_at"])
    prior_clock = target.attributes.get("last_observed_at")
    if not prior_clock or observed > datetime.fromisoformat(prior_clock):
        target.attributes = {
            **target.attributes,
            "last_observed_at": observed.isoformat(),
        }
    if db.get(BankStatement, statement_id):
        return statement_id
    coverage = payload["coverage"]
    observed = datetime.fromisoformat(payload["captured_at"])
    db.add(
        BankStatement(
            id=statement_id,
            tenant_id=tenant,
            account_id=account,
            content_hash=content_hash,
            coverage_start=date.fromisoformat(coverage["first"]),
            coverage_end=date.fromisoformat(coverage["through"]),
            complete=bool(coverage.get("complete_from_account_opening")),
            observed_at=observed,
            payload=payload,
        )
    )
    db.flush()
    newer_complete = db.scalar(
        select(BankStatement.id)
        .where(
            BankStatement.account_id == account,
            BankStatement.complete.is_(True),
            BankStatement.observed_at > observed,
            BankStatement.coverage_start <= date.fromisoformat(coverage["first"]),
            BankStatement.coverage_end >= date.fromisoformat(coverage["through"]),
        )
        .limit(1)
    )
    if newer_complete:
        return statement_id  # Retain late evidence without replacing a newer complete projection.
    records = []
    seen = set()
    for row in payload["transactions"]:
        if row["id"] in seen:
            raise ValueError("Duplicate transaction identity in statement")
        seen.add(row["id"])
        amount = Decimal(str(row["signed_amount"])).quantize(Decimal(".00000001"))
        if not amount.is_finite():
            raise ValueError("Non-finite bank amount")
        booked = date.fromisoformat(row["day"][:10])
        if (
            not date.fromisoformat(coverage["first"])
            <= booked
            <= date.fromisoformat(coverage["through"])
        ):
            raise ValueError("Transaction outside statement coverage")
        records.append(
            dict(
                id=stable_id(account, "transaction", row["id"]),
                tenant_id=tenant,
                account_id=account,
                statement_id=statement_id,
                external_reference=row["id"],
                booked_on=booked,
                value_on=None,
                signed_amount=amount,
                status="posted",
                category=row.get("category"),
                reversal_of_id=None,
                attributes={"source": payload["source"]},
                observed_at=observed,
            )
        )
    upsert(db, BankTransaction, records)
    if coverage.get("complete_from_account_opening"):
        # Absence in a declared full snapshot is source state, not an invented refund.
        db.execute(
            update(BankTransaction)
            .where(
                BankTransaction.account_id == account,
                BankTransaction.booked_on.between(
                    date.fromisoformat(coverage["first"]),
                    date.fromisoformat(coverage["through"]),
                ),
                BankTransaction.external_reference.not_in(seen),
            )
            .values(status="source_missing", observed_at=observed)
        )
    # This is an explicit reconstruction basis, not an observed bank balance.
    if coverage.get("complete_from_account_opening"):
        balance = sum(
            (Decimal(str(row["signed_amount"])) for row in payload["transactions"]),
            Decimal(0),
        )
        as_of = datetime.combine(
            date.fromisoformat(coverage["through"]),
            time(23, 59, 59),
            ZoneInfo(target.attributes.get("timezone", "America/Sao_Paulo")),
        )
        upsert(
            db,
            BankBalanceObservation,
            [
                dict(
                    id=stable_id(statement_id, "balance", "booked"),
                    tenant_id=tenant,
                    account_id=account,
                    as_of=as_of,
                    kind="booked",
                    position="closing",
                    amount=balance,
                    includes_credit_limit=False,
                    confirmed=False,
                    external_reference=statement_id,
                    observed_at=observed,
                    attributes={
                        "basis": "complete_transaction_history",
                        "completeness": coverage.get("completeness_basis"),
                        "opening_condition": "zero_before_first_transaction",
                        "statement_id": statement_id,
                    },
                )
            ],
        )
    return statement_id
