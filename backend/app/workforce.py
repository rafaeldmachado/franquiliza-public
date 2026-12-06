"""Store scheduling and coverage planning, separate from attendance capture."""

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from pydantic import AwareDatetime, BaseModel, Field, model_validator
from sqlalchemy import DateTime, cast, or_, select

from .auth import authorize, identity
from .db import Event, Membership, Record, Store, Tenant, now, tenant_session, uid

router = APIRouter(prefix="/api/v1/stores/{store_id}/workforce")
DAY = timedelta(days=1)
SETTINGS = "workforce_settings"
PROFILE = "workforce_profile"
ABSENCE = "workforce_absence"


class Opening(BaseModel):
    start: time
    end: time
    minimum: int = Field(ge=1, le=100)

    @model_validator(mode="after")
    def valid(self):
        if self.start.tzinfo or self.end.tzinfo or self.start == self.end:
            raise ValueError("Use horários locais distintos")
        return self


class Policy(BaseModel):
    daily_minutes: int = Field(480, ge=60, le=1440)
    weekly_minutes: int = Field(2640, ge=60, le=10080)
    rest_minutes: int = Field(660, ge=0, le=2880)
    overtime_minutes: int = Field(120, ge=0, le=720)
    break_over_four: int = Field(15, ge=0, le=240)
    break_over_six: int = Field(60, ge=0, le=240)
    weekly_rest_minutes: int = Field(1440, ge=60, le=2880)
    reference: str = Field("", max_length=200)
    weekly: dict[int, Opening] = Field(default_factory=dict, max_length=7)
    exceptions: dict[date, Opening | None] = Field(default_factory=dict, max_length=366)
    terminal_enabled: bool = True


class SettingsUpdate(Policy):
    version: int = Field(0, ge=0)

    @model_validator(mode="after")
    def valid(self):
        if set(self.weekly) - set(range(7)):
            raise ValueError("Dias da semana devem estar entre 0 e 6")
        return self


class Employment(BaseModel):
    start: date
    end: date | None = None


class ProfileUpdate(BaseModel):
    version: int = Field(0, ge=0)
    periods: list[Employment] = Field(default_factory=list, max_length=30)
    weekly_minutes: int | None = Field(None, ge=60, le=10080)

    @model_validator(mode="after")
    def valid(self):
        for i, period in enumerate(self.periods):
            if period.end and period.end < period.start:
                raise ValueError("Fim do vínculo anterior ao início")
            if i and (
                not self.periods[i - 1].end or self.periods[i - 1].end >= period.start
            ):
                raise ValueError("Os vínculos devem estar em ordem e sem sobreposição")
        return self


class AbsenceInput(BaseModel):
    subject: str = Field(min_length=1, max_length=200)
    start: date
    end: date
    category: Literal["vacation", "leave", "unavailable"]

    @model_validator(mode="after")
    def valid(self):
        if self.end < self.start or (self.end - self.start).days > 366:
            raise ValueError("Informe um período de até 367 dias")
        return self


class Assignment(BaseModel):
    subject: str = Field(min_length=1, max_length=200)
    start: AwareDatetime
    end: AwareDatetime
    break_minutes: int = Field(0, ge=0, le=240)
    break_start: AwareDatetime | None = None

    @model_validator(mode="after")
    def valid(self):
        start, end = (
            self.start.astimezone(timezone.utc),
            self.end.astimezone(timezone.utc),
        )
        if (
            not start < end <= start + DAY
            or self.break_minutes * 60 >= (end - start).total_seconds()
        ):
            raise ValueError("Turno ou intervalo inválido")
        if self.break_start and (
            not self.break_minutes
            or not start <= self.break_start
            or self.break_start + timedelta(minutes=self.break_minutes) > end
        ):
            raise ValueError("O intervalo deve estar dentro do turno")
        return self


class Scenario(BaseModel):
    start: date
    end: date
    additions: list[Assignment] = Field(default_factory=list, max_length=40)
    remove_shift_ids: list[str] = Field(default_factory=list, max_length=40)
    unavailable_subjects: list[str] = Field(default_factory=list, max_length=40)
    policy: SettingsUpdate | None = None


class SwapInput(BaseModel):
    first_id: str = Field(min_length=1, max_length=100)
    second_id: str = Field(min_length=1, max_length=100)
    first_version: int = Field(ge=1)
    second_version: int = Field(ge=1)
    reason: str = Field(min_length=3, max_length=500)
    allow_warnings: bool = False


def records(db, a, kind, *, all_stores=False):
    query = select(Record).where(Record.tenant_id == a.tenant_id, Record.kind == kind)
    return query if all_stores else query.where(Record.store_id == a.store_id)


def scoped_record(db, a, kind, id):
    row = db.scalar(records(db, a, kind).where(Record.id == id))
    if not row:
        raise HTTPException(404, "Registro não encontrado")
    return row


def lock_tenant(db, a):
    db.scalar(select(Tenant.id).where(Tenant.id == a.tenant_id).with_for_update())


def log_event(db, a, kind, data, *, subject=None, key=None, at=None):
    row = Event(
        tenant_id=a.tenant_id,
        store_id=a.store_id,
        subject=subject or a.subject,
        kind=kind,
        data={**data, "actor": a.subject},
        idempotency_key=key or uid(),
        created_at=at or now(),
    )
    db.add(row)
    return row


def saved(db, a, kind, source_id):
    return db.scalar(records(db, a, kind).where(Record.source_id == source_id))


def require_terminal(db, a):
    policy = saved(db, a, SETTINGS, "policy")
    if policy and not policy.data.get("terminal_enabled", True):
        raise HTTPException(403, "O terminal de presença está desabilitado nesta loja")


def save_version(db, a, kind, source_id, payload, version):
    row = saved(db, a, kind, source_id)
    before = row.data if row else {}
    if before.get("version", 0) != version:
        raise HTTPException(409, "Registro atualizado. Recarregue e tente novamente.")
    result = {**payload, "version": version + 1}
    if row:
        row.data, row.updated_at = result, now()
    else:
        db.add(
            Record(
                tenant_id=a.tenant_id,
                store_id=a.store_id,
                kind=kind,
                source_id=source_id,
                data=result,
            )
        )
    log_event(
        db,
        a,
        kind + ".updated",
        {"source_id": source_id, "before": before, "after": result},
    )
    return result


def roster(db, a):
    people = db.scalars(
        select(Membership)
        .where(
            Membership.tenant_id == a.tenant_id,
            Membership.active.is_(True),
            or_(Membership.store_id == a.store_id, Membership.store_id.is_(None)),
        )
        .order_by(Membership.store_id.asc().nulls_last(), Membership.subject)
    ).all()
    result = {}
    for member in people:
        result.setdefault(member.subject, member.name)
    return result


def bounds(start, end, zone, maximum=31):
    if end < start or (end - start).days >= maximum:
        raise HTTPException(422, f"Selecione um período de até {maximum} dias")
    return midnight(start, zone), midnight(end + DAY, zone)


def midnight(day, zone):
    return datetime.combine(day, time.min, zone).astimezone(timezone.utc)


def parse(value):
    return datetime.fromisoformat(value).astimezone(timezone.utc)


def shift_rows(db, a, lower, upper, *, all_stores=False, subject=None):
    query = records(db, a, "shift", all_stores=all_stores).where(
        Record.data["cancelled"].as_boolean().is_not(True),
        cast(Record.data["start"].as_string(), DateTime(timezone=True)) < upper,
        cast(Record.data["end"].as_string(), DateTime(timezone=True)) > lower,
    )
    if subject:
        query = query.where(Record.data["subject"].as_string() == subject)
    return [
        {"id": row.id, "store_id": row.store_id, **row.data}
        for row in db.scalars(query)
    ]


def profile_block(profile, start, end, zone):
    first = start.astimezone(zone).date()
    last = (end - timedelta(microseconds=1)).astimezone(zone).date()
    return bool(
        profile.get("periods")
        and not any(
            date.fromisoformat(p["start"]) <= first
            and (not p.get("end") or date.fromisoformat(p["end"]) >= last)
            for p in profile["periods"]
        )
    )


def absences(db, a, start, end, *, subject=None):
    query = records(db, a, ABSENCE, all_stores=True).where(
        Record.data["cancelled"].as_boolean().is_not(True),
        Record.data["start"].as_string() <= (end + DAY).isoformat(),
        Record.data["end"].as_string() >= (start - DAY).isoformat(),
    )
    if subject:
        query = query.where(Record.data["subject"].as_string() == subject)
    return [{"id": r.id, "store_id": r.store_id, **r.data} for r in db.scalars(query)]


def absent(entries, subject, start, end, zone):
    return any(
        p["subject"] == subject
        and (
            parse(p["start_at"])
            if p.get("start_at")
            else midnight(date.fromisoformat(p["start"]), zone)
        )
        < end
        and (
            parse(p["end_at"])
            if p.get("end_at")
            else midnight(date.fromisoformat(p["end"]) + DAY, zone)
        )
        > start
        for p in entries
    )


def validate_assignment(db, a, subject, start, end):
    if subject not in roster(db, a):
        raise HTTPException(422, "Colaborador não pertence à loja")
    zone = ZoneInfo(db.get(Store, a.store_id).timezone)
    row = saved(db, a, PROFILE, subject)
    if row and profile_block(row.data, start, end, zone):
        raise HTTPException(409, "Turno fora do período de vínculo na loja")
    entries = absences(
        db,
        a,
        start.astimezone(zone).date(),
        end.astimezone(zone).date(),
        subject=subject,
    )
    if absent(entries, subject, start, end, zone):
        raise HTTPException(409, "Colaborador indisponível no período")


@router.get("/configuration")
def configuration(store_id: str, c=Depends(identity)):
    a = authorize(c, store_id, "shifts:write")
    with tenant_session(a) as db:
        config = saved(db, a, SETTINGS, "policy")
        profiles = {r.source_id: r.data for r in db.scalars(records(db, a, PROFILE))}
        return {
            "policy": config.data
            if config
            else {"version": 0, **Policy().model_dump(mode="json")},
            "people": [
                {
                    "subject": subject,
                    "name": name,
                    **profiles.get(
                        subject, {"version": 0, "periods": [], "weekly_minutes": None}
                    ),
                }
                for subject, name in roster(db, a).items()
            ],
        }


@router.put("/configuration")
def configure(store_id: str, p: SettingsUpdate, c=Depends(identity)):
    a = authorize(c, store_id, "shifts:write")
    with tenant_session(a, write=True) as db:
        lock_tenant(db, a)
        return save_version(
            db,
            a,
            SETTINGS,
            "policy",
            p.model_dump(mode="json", exclude={"version"}),
            p.version,
        )


@router.put("/people/{subject}")
def configure_person(
    store_id: str, subject: str, p: ProfileUpdate, c=Depends(identity)
):
    a = authorize(c, store_id, "shifts:write")
    with tenant_session(a, write=True) as db:
        lock_tenant(db, a)
        if subject not in roster(db, a):
            raise HTTPException(404, "Colaborador não pertence à loja")
        return save_version(
            db,
            a,
            PROFILE,
            subject,
            p.model_dump(mode="json", exclude={"version"}),
            p.version,
        )


@router.post("/absences", status_code=201)
def add_absence(store_id: str, p: AbsenceInput, c=Depends(identity)):
    a = authorize(c, store_id, "shifts:write")
    with tenant_session(a, write=True) as db:
        lock_tenant(db, a)
        if p.subject not in roster(db, a):
            raise HTTPException(422, "Colaborador não pertence à loja")
        zone = ZoneInfo(db.get(Store, store_id).timezone)
        row = Record(
            tenant_id=a.tenant_id,
            store_id=store_id,
            kind=ABSENCE,
            source_id=uid(),
            data={
                **p.model_dump(mode="json"),
                "version": 1,
                "start_at": midnight(p.start, zone).isoformat(),
                "end_at": midnight(p.end + DAY, zone).isoformat(),
            },
        )
        db.add(row)
        db.flush()
        log_event(
            db,
            a,
            "workforce.absence.created",
            {"id": row.id, **row.data},
            subject=p.subject,
        )
        return {"id": row.id, **row.data}


@router.delete("/absences/{id}")
def cancel_absence(store_id: str, id: str, version: int, c=Depends(identity)):
    a = authorize(c, store_id, "shifts:write")
    with tenant_session(a, write=True) as db:
        lock_tenant(db, a)
        row = scoped_record(db, a, ABSENCE, id)
        if row.data["version"] != version or row.data.get("cancelled"):
            raise HTTPException(409, "A ausência já foi alterada")
        row.data = {**row.data, "cancelled": True, "version": version + 1}
        row.updated_at = now()
        log_event(
            db,
            a,
            "workforce.absence.cancelled",
            {"id": id, "version": version + 1},
            subject=row.data["subject"],
        )
        return {"ok": True}


def segments(shift):
    start, end = parse(shift["start"]), parse(shift["end"])
    minutes = shift["break_minutes"]
    if shift.get("break_start") and minutes:
        pause = parse(shift["break_start"])
        return [(start, pause), (pause + timedelta(minutes=minutes), end)]
    return [(start, end)]


def minutes_between(start, end):
    return max(0, (end - start).total_seconds() / 60)


def planned_minutes(shift, lower=None, upper=None):
    start, end = parse(shift["start"]), parse(shift["end"])
    lower, upper = lower or start, upper or end
    gross = sum(
        minutes_between(max(s, lower), min(e, upper)) for s, e in segments(shift)
    )
    if shift["break_minutes"] and not shift.get("break_start"):
        gross -= shift["break_minutes"] * (gross / minutes_between(start, end))
    return gross


def split_days(start, end, zone):
    cursor = start.astimezone(zone).date()
    while midnight(cursor, zone) < end:
        lower, upper = midnight(cursor, zone), midnight(cursor + DAY, zone)
        if upper > start:
            yield cursor, lower, upper
        cursor += DAY


def week_start(day):
    return day - timedelta(days=day.weekday())


def brazil_weekly_reference(week):
    """General EC 141 transition for planning. Apply by the last day of a split week."""
    last = week + 6 * DAY
    if last >= date(2027, 12, 16):
        return 2400, 2
    if last >= date(2026, 12, 16):
        return 2520, 2
    return 2640, 1


def employee_warnings(shift, peers, profile, off, policy, zone):
    start, end = parse(shift["start"]), parse(shift["end"])
    subject = shift["subject"]
    related = [p for p in peers if p["subject"] == subject and p["id"] != shift["id"]]
    warnings = []
    if profile_block(profile, start, end, zone):
        warnings.append("employment")
    if absent(off, subject, start, end, zone):
        warnings.append("absence")
    rest = timedelta(minutes=policy.rest_minutes)
    for other in related:
        s, e = parse(other["start"]), parse(other["end"])
        if s < end and e > start:
            warnings.append("overlap")
        elif s < end + rest and e > start - rest:
            warnings.append("rest")
    for day, lower, upper in split_days(start, end, zone):
        total = sum(planned_minutes(p, lower, upper) for p in [shift, *related])
        if total > policy.daily_minutes + policy.overtime_minutes + 0.01:
            warnings.append("overtime_limit")
        elif total > policy.daily_minutes + 0.01:
            warnings.append("daily")
        if (
            day.weekday() == 6
            or day == start.astimezone(zone).date()
            or day.weekday() == 0
        ):
            week = week_start(day)
            ws, we = midnight(week, zone), midnight(week + 7 * DAY, zone)
            weekly = sum(planned_minutes(p, ws, we) for p in [shift, *related])
            statutory_minutes, rest_days = brazil_weekly_reference(week)
            weekly_limit = min(
                profile.get("weekly_minutes") or policy.weekly_minutes,
                statutory_minutes,
            )
            if weekly > weekly_limit + 0.01:
                warnings.append("weekly")
            cursor, blocks = ws, 0
            for s, e in sorted(
                (parse(p["start"]), parse(p["end"])) for p in [shift, *related]
            ):
                if s >= we or e <= ws:
                    continue
                blocks += int(minutes_between(cursor, s) // policy.weekly_rest_minutes)
                cursor = max(cursor, min(e, we))
            blocks += int(minutes_between(cursor, we) // policy.weekly_rest_minutes)
            if blocks < rest_days:
                warnings.append("weekly_rest")
    work = planned_minutes(shift)
    minimum = (
        policy.break_over_six
        if work > 360
        else policy.break_over_four
        if work > 240
        else 0
    )
    if shift["break_minutes"] < minimum:
        warnings.append("break")
    if shift["break_minutes"] and not shift.get("break_start"):
        warnings.append("unplaced_break")
    return list(dict.fromkeys(warnings))


def opening_windows(start, end, policy, zone):
    lower, upper = midnight(start, zone), midnight(end + DAY, zone)
    edges = defaultdict(list)
    for day in (start - DAY + i * DAY for i in range((end - start).days + 2)):
        window = (
            policy.exceptions.get(day)
            if day in policy.exceptions
            else policy.weekly.get(day.weekday())
        )
        if not window:
            continue
        first = datetime.combine(day, window.start, zone).astimezone(timezone.utc)
        last_day = day + DAY if window.end < window.start else day
        last = datetime.combine(last_day, window.end, zone).astimezone(timezone.utc)
        if day != last_day and last_day in policy.exceptions:
            last = min(last, midnight(last_day, zone))
        first, last = max(first, lower), min(last, upper)
        if first < last:
            edges[first].append((window.minimum, 1))
            edges[last].append((window.minimum, -1))
    active = defaultdict(int)
    previous = lower
    for point, changes in sorted(edges.items()):
        if active and previous < point:
            yield previous, point, max(active)
        for minimum, delta in changes:
            active[minimum] += delta
            if not active[minimum]:
                del active[minimum]
        previous = point


def coverage(shifts, windows):
    results = []
    for start, end, minimum in windows:
        changes = defaultdict(int, {start: 0, end: 0})
        for shift in shifts:
            for first, last in segments(shift):
                first, last = max(first, start), min(last, end)
                if first < last:
                    changes[first] += 1
                    changes[last] -= 1
        level, previous = 0, start
        for point in sorted(changes):
            if previous < point:
                if (
                    results
                    and results[-1]["end"] == previous
                    and (results[-1]["staffed"], results[-1]["minimum"])
                    == (level, minimum)
                ):
                    results[-1]["end"] = point
                else:
                    results.append(
                        {
                            "start": previous,
                            "end": point,
                            "staffed": level,
                            "minimum": minimum,
                        }
                    )
            level += changes[point]
            previous = point
    return results


def planning_context(db, a, start, end, zone):
    first = week_start(start) - DAY * 2
    last = week_start(end) + DAY * 8
    available = roster(db, a)
    profiles = {p.source_id: p.data for p in db.scalars(records(db, a, PROFILE))}
    absence_rows = absences(db, a, first, last)
    scheduled = shift_rows(
        db, a, midnight(first, zone), midnight(last, zone), all_stores=True
    )
    row = saved(db, a, SETTINGS, "policy")
    policy = Policy.model_validate(row.data) if row else Policy()
    return available, profiles, absence_rows, scheduled, policy


def make_plan(db, a, p):
    zone = ZoneInfo(db.get(Store, a.store_id).timezone)
    lower, upper = bounds(p.start, p.end, zone)
    people, profiles, off, scheduled, policy = planning_context(
        db, a, p.start, p.end, zone
    )
    original_off = off
    if set(p.unavailable_subjects) - set(people):
        raise HTTPException(
            422, "Selecione colaboradores da loja para simular ausências"
        )
    off = [
        *off,
        *(
            {
                "id": f"simulated-{i}",
                "store_id": a.store_id,
                "subject": subject,
                "start": p.start.isoformat(),
                "end": p.end.isoformat(),
                "simulated": True,
            }
            for i, subject in enumerate(p.unavailable_subjects)
        ),
    ]
    original_policy = policy
    if p.policy:
        policy = p.policy
    original = [
        s
        for s in scheduled
        if s["store_id"] == a.store_id
        and parse(s["start"]) < upper
        and parse(s["end"]) > lower
    ]
    if set(p.remove_shift_ids) - {s["id"] for s in original}:
        raise HTTPException(422, "Selecione turnos da loja dentro do período")
    projected = [s for s in scheduled if s["id"] not in p.remove_shift_ids]
    for i, entry in enumerate(p.additions):
        if entry.subject not in people or not lower <= entry.start < entry.end <= upper:
            raise HTTPException(
                422, "O cenário exige colaboradores e turnos do período selecionado"
            )
        projected.append(
            {
                **entry.model_dump(mode="json"),
                "id": f"scenario-{i}",
                "store_id": a.store_id,
                "published": False,
            }
        )
    local = [
        s
        for s in projected
        if s["store_id"] == a.store_id
        and parse(s["start"]) < upper
        and parse(s["end"]) > lower
    ]
    warnings = []
    eligible = []
    for shift in local:
        flags = employee_warnings(
            shift, projected, profiles.get(shift["subject"], {}), off, policy, zone
        )
        if shift["subject"] not in people:
            flags.insert(0, "inactive")
        if flags:
            warnings.append(
                {
                    "shift_id": shift["id"],
                    "subject": shift["subject"],
                    "start": shift["start"],
                    "codes": flags,
                }
            )
        if not set(flags) & {"employment", "absence", "inactive"}:
            eligible.append(shift)
    windows = list(opening_windows(p.start, p.end, policy, zone))

    def summarise(items, opening):
        slots = coverage(items, opening)
        missing = [x for x in slots if x["staffed"] < x["minimum"]]
        return {
            "planned_minutes": round(
                sum(planned_minutes(s, lower, upper) for s in items)
            ),
            "gap_minutes": round(
                sum(minutes_between(x["start"], x["end"]) for x in missing)
            ),
            "missing_staff_minutes": round(
                sum(
                    minutes_between(x["start"], x["end"])
                    * (x["minimum"] - x["staffed"])
                    for x in missing
                )
            ),
            "gaps": missing,
        }

    baseline = [
        s
        for s in original
        if s["subject"] in people
        and not absent(
            original_off, s["subject"], parse(s["start"]), parse(s["end"]), zone
        )
        and not profile_block(
            profiles.get(s["subject"], {}), parse(s["start"]), parse(s["end"]), zone
        )
    ]
    result = summarise(eligible, windows)
    suggestions = []
    for gap in result["gaps"][:30]:
        if gap["end"] - gap["start"] < timedelta(minutes=15):
            continue
        start = gap["start"]
        # Suggest a continuous work segment. Longer gaps can be split across colleagues.
        end = min(
            gap["end"],
            start + timedelta(minutes=min(policy.daily_minutes, 240)),
            midnight(start.astimezone(zone).date() + DAY, zone),
        )
        if end - start < timedelta(minutes=15):
            continue
        week = week_start(start.astimezone(zone).date())
        ordered = sorted(
            people,
            key=lambda subject: (
                sum(
                    planned_minutes(
                        s, midnight(week, zone), midnight(week + 7 * DAY, zone)
                    )
                    for s in projected
                    if s["subject"] == subject
                ),
                people[subject].casefold(),
                subject,
            ),
        )
        for subject in ordered:
            suggestion = {
                "id": "suggestion",
                "subject": subject,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "break_minutes": 0,
            }
            if not employee_warnings(
                suggestion, projected, profiles.get(subject, {}), off, policy, zone
            ):
                suggestions.append(
                    {
                        **suggestion,
                        "id": f"suggestion-{len(suggestions)}",
                        "name": people[subject],
                    }
                )
                projected.append(suggestions[-1])
                break
    staffing = defaultdict(float)
    for shift in local:
        staffing[shift["subject"]] += planned_minutes(shift, lower, upper)
    return {
        "configured": bool(policy.weekly or policy.exceptions),
        "timezone": str(zone),
        "baseline": summarise(
            baseline, list(opening_windows(p.start, p.end, original_policy, zone))
        ),
        "scenario": result,
        "warnings": warnings,
        "suggestions": suggestions,
        "shifts": sorted(local, key=lambda x: (parse(x["start"]), x["id"])),
        "hours": [
            {
                "subject": subject,
                "name": people.get(subject, "Ex-colaborador"),
                "planned_minutes": round(value),
            }
            for subject, value in staffing.items()
        ],
        "absences": [
            x
            for x in off
            if x["store_id"] == a.store_id
            and not x.get("simulated")
            and x["start"] <= p.end.isoformat()
            and x["end"] >= p.start.isoformat()
        ],
    }


@router.get("/planning")
def planning(store_id: str, start: date, end: date, c=Depends(identity)):
    a = authorize(c, store_id, "shifts:write")
    with tenant_session(a) as db:
        return make_plan(db, a, Scenario(start=start, end=end))


@router.post("/scenarios")
def scenario(store_id: str, p: Scenario, c=Depends(identity)):
    a = authorize(c, store_id, "shifts:write")
    with tenant_session(a) as db:
        return make_plan(db, a, p)


@router.post("/swaps")
def swap(store_id: str, p: SwapInput, c=Depends(identity)):
    a = authorize(c, store_id, "shifts:write")
    if p.first_id == p.second_id or not p.reason.strip():
        raise HTTPException(422, "Escolha dois turnos e informe o motivo")
    with tenant_session(a, write=True) as db:
        lock_tenant(db, a)
        first, second = [
            scoped_record(db, a, "shift", id) for id in (p.first_id, p.second_id)
        ]
        for row, version in ((first, p.first_version), (second, p.second_version)):
            if row.data.get("cancelled") or row.data.get("version", 1) != version:
                raise HTTPException(409, "A escala mudou. Recarregue antes da troca.")
            if parse(row.data["start"]) <= now():
                raise HTTPException(409, "A troca exige dois turnos futuros")
        if first.data["subject"] == second.data["subject"]:
            raise HTTPException(422, "Escolha colaboradores diferentes")
        zone = ZoneInfo(db.get(Store, store_id).timezone)
        changed = [
            {
                **row.data,
                "id": row.id,
                "subject": other.data["subject"],
                "version": row.data.get("version", 1) + 1,
            }
            for row, other in ((first, second), (second, first))
        ]
        days = [parse(row["start"]).astimezone(zone).date() for row in changed]
        if max(days) - min(days) > timedelta(days=31):
            raise HTTPException(422, "A troca deve envolver turnos em até 31 dias")
        _, profiles, off, peers, policy = planning_context(
            db, a, min(days), max(days), zone
        )
        peers = [s for s in peers if s["id"] not in (first.id, second.id)] + changed
        warnings = []
        for shift in changed:
            validate_assignment(
                db, a, shift["subject"], parse(shift["start"]), parse(shift["end"])
            )
            warnings.extend(
                employee_warnings(
                    shift, peers, profiles.get(shift["subject"], {}), off, policy, zone
                )
            )
        if "overlap" in warnings:
            raise HTTPException(409, "A troca cria um conflito de horários")
        warnings = list(
            dict.fromkeys(code for code in warnings if code != "unplaced_break")
        )
        if warnings and not p.allow_warnings:
            raise HTTPException(
                409,
                "A troca exige revisão dos alertas de jornada. Use a simulação ou confirme a revisão.",
            )
        before = [{"id": row.id, **row.data} for row in (first, second)]
        for row, value in zip((first, second), changed):
            row.data = {k: v for k, v in value.items() if k != "id"}
            row.updated_at = now()
        log_event(
            db,
            a,
            "shift.swapped",
            {
                "before": before,
                "after": changed,
                "reason": p.reason.strip(),
                "warnings": warnings,
            },
        )
        return {"shifts": changed, "warnings": warnings}
