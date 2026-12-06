from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import duckdb
import pytest

from app.bi.contracts import ReportRequest
from app.bi.retail_sales import month_projection
from app.catalog_configuration import CatalogRules
from app.forecast_calendar import DAY, ForecastCalendar, TradingCalendar
from app.prior_year_pace import PriorYearPace, days, month_end


@pytest.fixture
def example_calendar():
    path = Path(__file__).resolve().parents[2] / "docs/examples/forecast-calendar-br-sp-barueri.json"
    return CatalogRules.model_validate_json(path.read_text()).forecast_calendar


def test_events_follow_the_year_and_use_the_first_configured_group(example_calendar):
    calendar = TradingCalendar(example_calendar)
    assert calendar.group(date(2025, 3, 4)) == "carnival"
    assert calendar.group(date(2026, 2, 17)) == "carnival"
    assert calendar.group(date(2026, 11, 27)) == "black_friday"
    assert calendar.group(date(2026, 11, 26)) == "pre_black"
    assert calendar.group(date(2026, 12, 24)) == "eve"
    assert calendar.group(date(2026, 12, 20)) == "pre_christmas"
    assert TradingCalendar().group(date(2026, 12, 25)) is None


def test_prior_year_pace_uses_calendar_shape_and_stops_at_its_origin(example_calendar):
    origin = date(2026, 12, 4)
    history = []
    for stamp in days(date(2024, 11, 1), origin - DAY):
        value = 225 if stamp.month == 12 else 100
        if stamp.weekday() == 5:
            value *= 2
        if (stamp.month, stamp.day) == (12, 25):
            value = 0
        history.append((stamp, Decimal(value)))

    calendar = TradingCalendar(example_calendar)
    model = PriorYearPace(history, origin, calendar)
    regular, saturday, christmas = [
        model.predict(date(2026, 12, day)) for day in (11, 12, 25)
    ]
    assert saturday > regular > christmas
    assert regular > 200
    assert PriorYearPace(history[-90:], origin, calendar).predict(date(2026, 12, 11)) is None
    revised = history + [(origin, Decimal(99999)), (origin + DAY, None)]
    assert PriorYearPace(revised, origin, calendar).predict(date(2026, 12, 11)) == regular


def test_daily_shape_uses_recurring_peaks_and_preserves_the_forecast_budget():
    anchor = date(2026, 12, 4)
    calendar = TradingCalendar(ForecastCalendar(events=[
        {"group": "closed", "anchor": "fixed", "month": 12, "day": 25},
    ]))
    history = [
        (day, (300 if day.month == 12 and 18 <= day.day <= 24 else 100)
         * (1.5 if day.weekday() == 5 else 1))
        for day in days(date(2024, 12, 1), anchor - DAY)
    ]
    model = PriorYearPace(history, anchor, calendar)
    baseline = {
        day: Decimal(str(model.predict(day)))
        for day in days(anchor + DAY, month_end(anchor))
    }
    forecast = model.shape_remaining(baseline)
    peak_days = list(days(date(2026, 12, 18), date(2026, 12, 24)))
    assert sum(forecast[day] for day in peak_days) > Decimal("1.25") * sum(baseline[day] for day in peak_days)
    assert forecast[date(2026, 12, 25)] == baseline[date(2026, 12, 25)]
    assert sum(forecast.values()).quantize(Decimal(".01")) == sum(baseline.values()).quantize(Decimal(".01"))
    assert min(forecast.values()) >= 0

    one_year = PriorYearPace([(day, value) for day, value in history if day.year > 2024], anchor, calendar)
    single_year = one_year.shape_remaining(baseline)
    assert sum(forecast[day] for day in peak_days) > sum(single_year[day] for day in peak_days)


def test_prior_year_replay_matches_weekdays_and_keeps_calendar_days_fixed():
    anchor = date(2026, 7, 3)
    monday = date(2026, 7, 13)
    month = date(2025, 7, 1)
    calendar = TradingCalendar(ForecastCalendar(events=[
        {"group": "closure", "anchor": "fixed", "month": 7, "day": 15},
    ]))
    history = [
        (day, 200 if day == date(2025, 7, 14) else 100)
        for day in days(date(2025, 1, 1), anchor - DAY)
    ]
    model = PriorYearPace(history, anchor, calendar)
    baseline = {
        day: Decimal(str(model.predict(day)))
        for day in days(anchor + DAY, month_end(anchor))
    }
    replay = model._weekday_replay([day for day in baseline if not calendar.group(day)], month)
    # Monday July 13 matches Monday July 14 in the prior year. Its neighboring
    # Mondays both sold 100, so the replay uses 60% of 200 and 40% of 100.
    assert replay[monday] == 160
    assert replay[monday - DAY] == 100
    assert monday + DAY not in replay  # Matched prior-year date is a configured event.
    assert date(2026, 7, 31) not in replay  # Closest matching weekday falls in August.

    forecast = model.shape_remaining(baseline)
    assert forecast[monday] > baseline[monday]
    assert forecast[monday + 2 * DAY] == baseline[monday + 2 * DAY]
    assert sum(forecast.values()).quantize(Decimal(".01")) == sum(baseline.values()).quantize(Decimal(".01"))


@pytest.fixture
def sales_snapshot():
    zone = ZoneInfo("America/Sao_Paulo")
    with duckdb.connect() as con:
        con.execute("SET VARIABLE bi_source = 'source'")
        con.execute("SET VARIABLE bi_timezone = 'America/Sao_Paulo'")
        con.execute("CREATE TABLE s(day DATE, revenue DECIMAL(20,2), occurred_at TIMESTAMPTZ)")
        con.execute("""
            CREATE TABLE bi_streams(connection_id VARCHAR, resource VARCHAR, status VARCHAR,
                                    last_success_at TIMESTAMPTZ, quarantine_count BIGINT);
            CREATE TABLE bi_errors(connection_id VARCHAR, resource VARCHAR, errors BIGINT);
            INSERT INTO bi_streams VALUES ('source', 'sales_orders', 'completed',
                                          TIMESTAMPTZ '2026-12-04 19:00:00+00:00', 0)
        """)
        con.executemany(
            "INSERT INTO s VALUES (?, ?, ?)",
            [
                (stamp, 100 if stamp.month != 12 else 200, datetime.combine(stamp, time(15), zone))
                for stamp in days(date(2024, 12, 1), date(2026, 12, 3))
            ] + [(date(2026, 12, 4), 50, datetime(2026, 12, 4, 13, tzinfo=zone))],
        )
        yield con, zone


def make_report(con, zone, calendar, anchor, live):
    request = ReportRequest(
        tenant_id="tenant", store_id="store", connection_id="source",
        topic="sales", start=anchor.replace(day=1), end=anchor,
        allowed_topics=["sales"], forecast_calendar=calendar,
    )
    return month_projection(con, request, {
        "today": anchor if live else anchor + DAY,
        "now": datetime.combine(anchor, time(16), zone),
    }, anchor)


def test_sales_chart_projects_each_day_from_realized_sales(sales_snapshot, example_calendar):
    con, zone = sales_snapshot
    anchor = date(2026, 12, 4)
    chart, gauges = make_report(con, zone, example_calendar, anchor, live=True)
    assert chart["projection_model"] == "prior-year-pace"
    assert chart["forecast_cutoff"] == anchor
    values = {int(point["label"]): point["values"] for point in chart["points"]}
    assert values[3]["forecast"] == values[3]["actual"] == Decimal(600)
    assert values[4]["actual"] == Decimal(650)
    assert values[5]["actual"] is None
    assert all(values[day]["forecast"] is not None for day in range(3, 32))
    assert values[31]["forecast"] == gauges[0]["value"]
    assert values[24]["forecast"] - values[23]["forecast"] != values[25]["forecast"] - values[24]["forecast"]


def test_sales_chart_steepens_before_a_repeated_peak(sales_snapshot, monkeypatch):
    con, zone = sales_snapshot
    anchor = date(2026, 12, 4)
    con.execute("""
        UPDATE s SET revenue = 3 * revenue
        WHERE year(day) < 2026 AND month(day) = 12 AND dayofmonth(day) BETWEEN 18 AND 24
    """)
    chart, gauges = make_report(con, zone, ForecastCalendar(), anchor, live=True)
    monkeypatch.setattr(PriorYearPace, "shape_remaining", lambda self, estimates: estimates)
    original, original_gauges = make_report(con, zone, ForecastCalendar(), anchor, live=True)

    forecast = [point["values"]["forecast"] for point in chart["points"]]
    baseline = [point["values"]["forecast"] for point in original["points"]]
    assert forecast[3] == baseline[3]
    assert forecast[23] - forecast[16] > baseline[23] - baseline[16]
    assert forecast[-1].quantize(Decimal(".01")) == baseline[-1].quantize(Decimal(".01"))
    assert gauges[0]["value"].quantize(Decimal(".01")) == original_gauges[0]["value"].quantize(Decimal(".01"))


def test_historical_projection_uses_only_sales_dated_at_or_before_the_cut(sales_snapshot):
    con, zone = sales_snapshot
    anchor = date(2026, 12, 3)
    chart, gauges = make_report(con, zone, ForecastCalendar(), anchor, live=False)
    assert chart["projection_model"] == "prior-year-pace"
    con.execute("UPDATE s SET revenue=999999 WHERE day > ?", [anchor])
    assert (chart, gauges) == make_report(con, zone, ForecastCalendar(), anchor, live=False)
    assert chart["points"][2]["values"]["forecast"] == Decimal(600)


def test_short_history_or_incomplete_sync_uses_the_weekday_fallback(sales_snapshot):
    con, zone = sales_snapshot
    anchor = date(2026, 12, 4)
    con.execute("UPDATE bi_streams SET quarantine_count=1")
    assert make_report(con, zone, ForecastCalendar(), anchor, live=True)[0]["projection_model"] == "weekday"
    con.execute("UPDATE bi_streams SET quarantine_count=0")
    con.execute("DELETE FROM s WHERE day < DATE '2026-09-01'")
    assert make_report(con, zone, ForecastCalendar(), anchor, live=True)[0]["projection_model"] == "weekday"
