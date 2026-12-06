"""Stage the Varejonline roster and publish only a complete, scoped snapshot."""

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from ..auth import Access
from ..db import Membership, Record, now, uid
from ..operations import audit, lock_store
from .client import ERPError
from .varejonline import PROVIDER, USER_ROSTER

STAGING = "erp_user_staging"
DIRECTORY = "erp_user"


def roster_scope(connection, kind):
    return (
        Record.tenant_id == connection.tenant_id,
        Record.store_id == connection.store_id,
        Record.kind == kind,
        Record.source_id.startswith(connection.id + ":", autoescape=True),
    )


def has_roster(connection):
    return connection.provider == PROVIDER and bool(connection.branch_id)


def roster_enabled(connection):
    return has_roster(connection) and USER_ROSTER in connection.config.get(
        "resources", ()
    )


def directory_item(item, branch_id):
    external_id = item.get("id")
    active = item.get("ativo")
    branches = item.get("idsEntidadesPermitidas")
    if type(external_id) is not int or external_id <= 0 or type(active) is not bool:
        raise ERPError("invalid_user_roster")
    if not active:
        return None
    if not isinstance(branches, list) or any(
        type(branch) is not int for branch in branches
    ):
        raise ERPError("invalid_user_roster")
    if not any(str(branch) == branch_id for branch in branches):
        return None
    third_party = item.get("terceiro")
    name = third_party.get("nome") if isinstance(third_party, dict) else None
    name = (
        name.strip()[:100] if isinstance(name, str) else ""
    ) or f"Usuário {external_id}"
    login = item.get("login")
    username = login.strip() if isinstance(login, str) else ""
    return str(external_id), {
        "name": name,
        "username": username if username and len(username) <= 100 else None,
    }


def stage_roster(db, connection, stream, payload):
    users = {}
    for item in payload:
        user = directory_item(item, connection.branch_id)
        if user:
            external_id, profile = user
            users[external_id] = profile
    if not users:
        return 0
    stage = insert(Record).values(
        [
            dict(
                id=uid(),
                tenant_id=connection.tenant_id,
                store_id=connection.store_id,
                kind=STAGING,
                source_id=f"{connection.id}:{external_id}",
                data={**profile, "cycle": stream.cycle_started_at.isoformat()},
                updated_at=now(),
            )
            for external_id, profile in users.items()
        ]
    )
    db.execute(
        stage.on_conflict_do_update(
            index_elements=["tenant_id", "store_id", "kind", "source_id"],
            set_={"data": stage.excluded.data, "updated_at": stage.excluded.updated_at},
        )
    )
    return len(users)


def publish_roster(db, connection, stream):
    access = Access(
        connection.tenant_id, connection.store_id, f"erp:{connection.id}", "", False
    )
    lock_store(db, access)
    cycle = stream.cycle_started_at.isoformat()
    staged = db.scalars(select(Record).where(*roster_scope(connection, STAGING))).all()
    users = {}
    db.execute(delete(Record).where(*roster_scope(connection, DIRECTORY)))
    for row in staged:
        if row.data["cycle"] == cycle:
            row.kind = DIRECTORY
            row.data = {"name": row.data["name"], "username": row.data.get("username")}
            users[row.source_id] = row.data["name"]
        else:
            db.delete(row)
    for member in db.scalars(
        select(Membership).where(
            Membership.tenant_id == connection.tenant_id,
            Membership.store_id == connection.store_id,
            Membership.erp_user_key.startswith(connection.id + ":", autoescape=True),
        )
    ):
        name = users.get(member.erp_user_key)
        active = name is not None
        if (member.active, member.name) == (active, name or member.name):
            continue
        member.active = active
        member.name = name or member.name
        audit(
            db,
            access,
            "membership.erp_synced",
            {
                "connection_id": connection.id,
                "membership_id": member.id,
                "active": active,
            },
            subject=member.subject,
        )
