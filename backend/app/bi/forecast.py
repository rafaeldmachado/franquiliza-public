"""Auditable weekly baselines, evaluated using only information available at each origin."""

from datetime import timedelta
from decimal import Decimal
from statistics import mean


def predict(history, day, model):
    if model == "seasonal-naive":
        cursor = day - timedelta(days=7)
        while cursor not in history and cursor >= min(history):
            cursor -= timedelta(days=7)
        return history.get(cursor)
    matches = [
        value
        for date, value in history.items()
        if date < day
        and day - date <= timedelta(days=56)
        and date.weekday() == day.weekday()
    ]
    return mean(matches) if matches else None


def forecast(daily, origin, horizon=30):
    """Return dates, point predictions and an empirical error band, never a promise."""
    if any(value is None for day, value in daily if day <= origin):
        return {
            "status": "insufficient",
            "reason": "Há valores desconhecidos no histórico de treinamento.",
        }
    known = {day: value for day, value in daily if day <= origin and value is not None}
    if not known or (origin - min(known)).days < 83 or len(known) < 28:
        return {
            "status": "insufficient",
            "reason": "São necessários 84 dias de histórico e 28 dias com vendas conhecidas.",
        }
    history = {
        min(known) + timedelta(days=n): Decimal(0)
        for n in range((origin - min(known)).days + 1)
    }
    history.update(known)
    first_test = origin - timedelta(days=27)
    results = {}
    for model in ("seasonal-naive", "weekday-mean"):
        residuals, absolute_actual = [], Decimal(0)
        for n in range(28):
            day = first_test + timedelta(days=n)
            prior = {date: value for date, value in history.items() if date < day}
            point = predict(prior, day, model)
            if point is not None:
                residuals.append(abs(history[day] - point))
                absolute_actual += abs(history[day])
        if len(residuals) == 28:
            results[model] = {
                "mae": mean(residuals),
                "errors": residuals,
                "wape": sum(residuals) / absolute_actual if absolute_actual else None,
            }
    if not results:
        return {
            "status": "insufficient",
            "reason": "Não há janelas completas para validar a previsão.",
        }
    model = min(results, key=lambda name: results[name]["mae"])
    validation = results[model]
    # This is an empirical absolute-error envelope, not a calibrated probability
    # guarantee or a multi-step confidence interval.
    error = sorted(validation["errors"])[
        int(Decimal("0.8") * (len(validation["errors"]) - 1))
    ]
    points = []
    for n in range(1, horizon + 1):
        day = origin + timedelta(days=n)
        # Future seasonal naïve repeats the final observed week, not generated observations.
        anchor = origin - timedelta(days=(origin.weekday() - day.weekday()) % 7)
        weekday_values = [
            value
            for date, value in history.items()
            if date > origin - timedelta(days=56) and date.weekday() == day.weekday()
        ]
        point = (
            history.get(anchor) if model == "seasonal-naive" else mean(weekday_values)
        )
        if point is None:
            return {
                "status": "insufficient",
                "reason": "Histórico insuficiente para este horizonte.",
            }
        points.append(
            {
                "date": day,
                "value": point,
                "lower": point - error,
                "upper": point + error,
            }
        )
    return {
        "status": "estimated",
        "model": model,
        "origin": origin,
        "validation_days": 28,
        "mae": validation["mae"],
        "wape": validation["wape"],
        "baseline_mae": results["seasonal-naive"]["mae"],
        "envelope": "Erro absoluto observado no backtest (percentil 80); sem garantia de cobertura futura.",
        "points": points,
    }
