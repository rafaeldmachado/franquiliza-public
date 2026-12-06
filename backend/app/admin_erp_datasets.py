"""Publish a verified ERP resource to a brand or a selected connection."""

import argparse
import json
import os

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select, text

from .db import Connection, Event, Session, Store
from .erp_models import DatasetShare
from .integrations.adapters import get_adapter
from .integrations.datasets import (
    product_recipients,
    shared_resources,
    upstream_namespace,
)
from .storefront_index import queue_catalog_refresh


def verified_namespace(connection, cipher):
    if not connection or not connection.branch_id or not connection.credentials:
        return None
    try:
        token = json.loads(cipher.decrypt(connection.credentials.encode()))
        return upstream_namespace(token.get("cnpj_empresa"))
    except (InvalidToken, ValueError, TypeError, AttributeError):
        return None


def publish(db, source_id, resource, *, brand=None, target_id=None):
    if bool(brand) == bool(target_id):
        raise ValueError("Choose a brand or a recipient connection")
    cipher = Fernet(os.environ["CREDENTIAL_KEY"].encode())
    # Serialize administrative changes to policy precedence and publisher selection.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('erp_dataset_shares'))"))
    source = db.get(Connection, source_id)
    namespace = verified_namespace(source, cipher)
    if not namespace or source.status != "connected":
        raise ValueError("Choose a bound, authorized publisher connection")
    adapter = get_adapter(source.provider)
    if resource not in adapter.shareable_resources or not adapter.is_enabled(
        source, resource
    ):
        raise ValueError("Choose an enabled resource that supports sharing")
    source.upstream_namespace = namespace
    policies = db.scalars(
        select(DatasetShare).where(DatasetShare.resource == resource)
    ).all()
    if resource in shared_resources(db, source.id):
        raise ValueError("A recipient cannot publish the same resource")

    if target_id:
        target = db.get(Connection, target_id)
        if (
            target_id == source_id
            or not target
            or target.provider != source.provider
            or verified_namespace(target, cipher) != namespace
        ):
            raise ValueError("Recipient must be bound to the same verified ERP source")
        if any(policy.source_connection_id == target_id for policy in policies):
            raise ValueError("A publisher cannot receive the same resource")
        target.upstream_namespace = namespace
        existing = next(
            (policy for policy in policies if policy.target_connection_id == target_id),
            None,
        )
        if existing and existing.source_connection_id != source.id:
            raise ValueError(
                "Remove the existing recipient policy before changing the publisher"
            )
    else:
        publisher_store = db.get(Store, source.store_id)
        if publisher_store.storefront_brand_id != brand:
            raise ValueError("Publisher must belong to the selected brand")
        existing = next(
            (
                policy
                for policy in policies
                if policy.brand_id == brand and policy.source_connection_id == source.id
            ),
            None,
        )
        for policy in policies:
            if policy.brand_id != brand or policy is existing:
                continue
            other = db.get(Connection, policy.source_connection_id)
            if (
                other.provider == source.provider
                and other.upstream_namespace == namespace
            ):
                raise ValueError(
                    "This brand already has a publisher for the same ERP source"
                )
        for connection in db.scalars(
            select(Connection)
            .join(Store, Store.id == Connection.store_id)
            .where(
                Store.storefront_brand_id == brand,
                Connection.provider == source.provider,
                Connection.branch_id != "",
            )
        ):
            if verified_namespace(connection, cipher) == namespace:
                connection.upstream_namespace = namespace

    if existing:
        return existing.id
    policy = DatasetShare(
        source_connection_id=source.id,
        resource=resource,
        brand_id=brand,
        target_connection_id=target_id,
    )
    db.add(policy)
    db.flush()
    if resource == "products":
        for recipient in product_recipients(db, source.id):
            queue_catalog_refresh(db, recipient.tenant_id, recipient.store_id)
    audit_policy(db, source, policy, "published")
    return policy.id


def audit_policy(db, source, policy, action):
    db.add(
        Event(
            tenant_id=source.tenant_id,
            store_id=source.store_id,
            subject="erp-dataset-operator",
            kind=f"erp.dataset_{action}",
            data={
                "policy_id": policy.id,
                "resource": policy.resource,
                "source_connection_id": source.id,
                "brand_id": policy.brand_id,
                "target_connection_id": policy.target_connection_id,
            },
        )
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("publish")
    create.add_argument("--source", required=True)
    create.add_argument("--resource", required=True)
    audience = create.add_mutually_exclusive_group(required=True)
    audience.add_argument("--brand")
    audience.add_argument("--target")
    remove = commands.add_parser("unpublish")
    remove.add_argument("--policy", required=True)
    args = parser.parse_args()
    try:
        with Session.begin() as db:
            if args.command == "publish":
                policy_id = publish(
                    db,
                    args.source,
                    args.resource,
                    brand=args.brand,
                    target_id=args.target,
                )
            else:
                db.execute(
                    text("SELECT pg_advisory_xact_lock(hashtext('erp_dataset_shares'))")
                )
                policy = db.get(DatasetShare, args.policy)
                if policy is None:
                    raise ValueError("Unknown share policy")
                audit_policy(
                    db,
                    db.get(Connection, policy.source_connection_id),
                    policy,
                    "unpublished",
                )
                if policy.resource == "products":
                    for recipient in product_recipients(db, policy.source_connection_id):
                        queue_catalog_refresh(db, recipient.tenant_id, recipient.store_id)
                db.delete(policy)
                policy_id = policy.id
    except ValueError as error:
        parser.error(str(error))
    print(policy_id)


if __name__ == "__main__":
    main()
