"""Store-scoped read model for linked bank balances."""

from sqlalchemy import select, true

from ..bank_balance_sync import BALANCE_KIND, STALE_AFTER
from ..bank_models import (
    BankAccount,
    BankAccountAllocation,
    BankBalanceFeed,
    BankBalanceObservation,
)
from ..db import now


def balance_status(feed):
    if feed.next_poll_at is None:
        return "paused"
    if feed.error == "certificate_expired" or (
        feed.certificate_expires_at and feed.certificate_expires_at <= now()
    ):
        return "certificate_expired"
    if feed.error == "credentials_pending":
        return "pending"
    if feed.error in ("consent_required", "http_404"):
        return "consent_required"
    if feed.error in (
        "credential_error",
        "invalid_certificate",
        "http_401",
        "http_402",
        "http_403",
    ):
        return "access_error"
    if feed.error:
        return "error"
    return "synced" if feed.last_sync_at else "pending"


def latest_balances(db, tenant_id, store_id):
    feed = BankBalanceFeed
    account = BankAccount
    allocation = BankAccountAllocation
    balance = BankBalanceObservation
    latest = (
        select(balance.amount, balance.as_of, balance.observed_at, balance.attributes)
        .where(
            balance.account_id == account.id,
            balance.tenant_id == account.tenant_id,
            balance.kind == BALANCE_KIND,
        )
        .order_by(balance.as_of.desc(), balance.id.desc())
        .limit(1)
        .lateral()
    )
    accounts = (
        select(
            account.id.label("account_id"),
            account.attributes.label("account_attributes"),
            latest.c.amount,
            latest.c.as_of,
            latest.c.observed_at,
            latest.c.attributes.label("balance_attributes"),
        )
        .select_from(account)
        .join(
            allocation,
            (allocation.account_id == account.id)
            & (allocation.tenant_id == account.tenant_id),
        )
        .join(latest, true())
        .where(
            account.tenant_id == feed.tenant_id,
            allocation.store_id == feed.store_id,
            account.provider == feed.provider,
            account.attributes["balance_feed_id"].astext == feed.id,
        )
        .lateral()
    )
    rows = db.execute(
        select(
            feed.id,
            feed.label,
            feed.error,
            feed.next_poll_at,
            feed.certificate_expires_at,
            feed.last_sync_at,
            accounts,
        )
        .outerjoin(accounts, true())
        .where(feed.tenant_id == tenant_id, feed.store_id == store_id)
        .order_by(feed.label, feed.id, accounts.c.account_id)
    )
    feeds = {}
    stale_before = now() - STALE_AFTER
    for row in rows:
        entry = feeds.setdefault(
            row.id,
            {
                "id": row.id,
                "label": row.label,
                "status": balance_status(row),
                "accounts": [],
            },
        )
        if row.account_id is None:
            continue
        entry["accounts"].append(
            {
                "id": row.account_id,
                "subtype": row.account_attributes["subtype"],
                "last_four": row.account_attributes["last_four"],
                "currency": row.balance_attributes["currency"],
                "amount": format(row.amount, "f"),
                "as_of": row.as_of,
                "reference_date": row.balance_attributes.get("reference_date"),
                "stale": entry["status"] != "synced"
                or row.observed_at != row.last_sync_at
                or row.as_of < stale_before,
            }
        )
    return list(feeds.values())
