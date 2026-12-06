"""Prior-year calendar shape, with a recent year-over-year adjustment."""

from calendar import monthrange
from collections import defaultdict
from decimal import Decimal
from statistics import mean

from .forecast_calendar import DAY, TradingCalendar

HISTORY_DAYS = 2 * 366 + 84


def days(start, end):
    return (start + index * DAY for index in range((end - start).days + 1))


def year_ago(stamp):
    year = stamp.year - 1
    return stamp.replace(year=year, day=min(stamp.day, monthrange(year, stamp.month)[1]))


def month_end(stamp):
    return stamp.replace(day=monthrange(stamp.year, stamp.month)[1])


def band(day):
    return (day - 1) // 10


def _redistribute(estimates, weights, share=Decimal(1)):
    if len(weights) < 2 or (total := sum(weights.values())) <= 0:
        return estimates
    budget = sum(estimates[day] for day in weights)
    revised = {
        day: (1 - share) * estimates[day] + share * value * budget / total
        for day, value in weights.items()
    }
    largest = max(revised, key=revised.get)
    revised[largest] += budget - sum(revised.values())
    return {**estimates, **revised}


class PriorYearPace:
    """Train on dates strictly before origin. A missing factor calls for a fallback."""

    def __init__(self, daily, origin, calendar=None):
        self.origin = origin
        self.calendar = calendar if calendar is not None else TradingCalendar()
        observed = {
            day: value
            for day, value in daily
            if origin - HISTORY_DAYS * DAY <= day < origin
        }
        self.history = {
            day: None if (value := observed.get(day, 0)) is None else float(value)
            for day in days(min(observed, default=origin), origin - DAY)
        }
        self._monthly = {}
        self.weekdays = None
        self.growth = None
        self.events = {}
        if not self.history:
            return
        recent = self._regular(origin - 84 * DAY, origin - DAY)
        if sum(self.history[day] > 0 for day in recent) < 28:
            return
        center = mean(self.history[day] for day in recent)
        weekday = [[] for _ in range(7)]
        for day in recent:
            weekday[day.weekday()].append(self.history[day])
        self.weekdays = [
            max(1e-6, (sum(values) + 2 * center) / (len(values) + 2))
            for values in weekday
        ]
        reference = year_ago(origin)
        older = self._regular(reference - 56 * DAY, reference - DAY)
        recent = self._regular(origin - 56 * DAY, origin - DAY)
        if min(len(older), len(recent)) < 14:
            return
        if min(self._level(older), self._level(recent)) <= 0:
            return
        ratio = self._level(recent) / max(.05, self._level(older))
        self.growth = .30 + .70 * min(1.8, max(.45, ratio))
        self.events = self._event_factors()

    def _regular(self, start, end):
        return [
            day for day in days(start, end)
            if self.history.get(day) is not None and not self.calendar.group(day)
        ]

    def _level(self, sample):
        return mean(self.history[day] / self.weekdays[day.weekday()] for day in sample)

    def _event_factors(self):
        ratios = defaultdict(list)
        for day, amount in self.history.items():
            group = self.calendar.group(day)
            if not group or amount is None:
                continue
            reference = [
                self.history[peer]
                for step in (-4, -3, -2, -1, 1, 2, 3, 4)
                if self.history.get(peer := day + 7 * step * DAY) is not None
                and not self.calendar.group(peer)
            ]
            if len(reference) >= 2 and (level := mean(reference)) > 0:
                ratios[group].append(min(4.0, max(0.0, amount / level)))
        factors = {}
        for group, sample in ratios.items():
            prior = self.calendar.policy.prior_weights.get(group, 2.5)
            factors[group] = (sum(sample) + prior) / (len(sample) + prior)
        return factors

    def _profile(self, comparable):
        comparable = comparable.replace(day=1)
        if comparable not in self._monthly:
            self._monthly[comparable] = None
            if self.growth is not None and month_end(comparable) < self.origin:
                recorded = [self.history.get(day) for day in days(comparable, month_end(comparable))]
                regular = self._regular(comparable, month_end(comparable))
                if len(regular) >= 12 and None not in recorded and any(recorded):
                    self._monthly[comparable] = self._band_profile(regular)
        return self._monthly[comparable]

    def _band_profile(self, regular):
        level = self._level(regular)
        bands = [[day for day in regular if band(day.day) == i] for i in range(4)]
        return [.65 * level + .35 * (self._level(sample) if sample else level) for sample in bands]

    def _daily_profile(self, month):
        regular = self._regular(month, month_end(month))
        if len(regular) < 12:
            return {}
        normalized = {day.day: self.history[day] / self.weekdays[day.weekday()] for day in regular}
        profile = self._band_profile(regular)
        ratios = {}
        for day in days(month, month_end(month)):
            peers = [normalized[i] for i in range(day.day - 2, day.day + 3) if i in normalized]
            level = profile[band(day.day)]
            if len(peers) >= 3 and level > 0:
                ratios[day.day] = mean(peers) / level
        return ratios

    def _recurring_shape(self, estimates, regular, previous):
        profiles = [self._daily_profile(previous), self._daily_profile(year_ago(previous))]
        weights = {}
        for day in regular:
            a, b = (profile.get(day.day, 1) for profile in profiles)
            # Use the weaker observation when both years agree on a material move.
            if min(a, b) > 1.15:
                weights[day] = Decimal(str(min(2.0, a, b)))
            elif max(a, b) < .85:
                weights[day] = Decimal(str(max(.4, a, b)))
        if not weights:
            return estimates
        return _redistribute(estimates, {day: estimates[day] * weights.get(day, 1) for day in regular})

    def _weekday_replay(self, regular, previous):
        profile = self._profile(previous)
        if profile is None:
            return {}
        weights = {}
        for day in regular:
            comparable = year_ago(day)
            offset = (day.weekday() - comparable.weekday() + 3) % 7 - 3
            peer = comparable + offset * DAY
            if peer.month != previous.month or self.calendar.group(peer):
                continue
            amount = self.history.get(peer)
            if amount is None:
                continue
            neighbors = [
                self.history[neighbor]
                for neighbor in (peer - 7 * DAY, peer + 7 * DAY)
                if neighbor.month == previous.month and self.history.get(neighbor) is not None
                and not self.calendar.group(neighbor)
            ]
            if neighbors:
                amount = .60 * amount + .40 * mean(neighbors)
            baseline = self.weekdays[peer.weekday()] * profile[band(peer.day)]
            # Bound the influence of single-day promotions, closures and returns.
            if baseline > 0:
                weights[day] = Decimal(str(min(2 * baseline, max(.5 * baseline, amount))))
        return weights

    def shape_remaining(self, estimates):
        """Use recurring date peaks and the prior-year weekday profile within the same budget."""
        regular = [day for day in estimates if not self.calendar.group(day)]
        if len(regular) < 2:
            return estimates
        previous = year_ago(regular[0].replace(day=1))
        shaped = self._recurring_shape(estimates, regular, previous)
        return _redistribute(shaped, self._weekday_replay(regular, previous), Decimal(".20"))

    def _weight(self, day, profile):
        return (
            self.weekdays[day.weekday()]
            * profile[band(day.day)]
            * self.events.get(self.calendar.group(day), 1.0)
        )

    def predict(self, day):
        profile = self._profile(year_ago(day))
        return None if profile is None else max(0, self._weight(day, profile) * self.growth)
