"""Pure calculation functions for the training stipend planning tool.

All inputs and outputs use integer grosze/Decimal. This module has no Qt or
database dependencies so its approved rules can be tested independently.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from fractions import Fraction
from math import ceil


INTERNSHIP_MIN_HOURS = 20
INTERNSHIP_STANDARD_HOURS = 40
INTERNSHIP_REDUCED_HOURS = 35


def dec(value) -> Decimal:
    result = Decimal(str(value))
    if not result.is_finite():
        raise ValueError("Wartość musi być skończoną liczbą.")
    return result


def round_grosze(value: Decimal) -> int:
    return int(value.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def stipend_for_person(benefit_grosze: int, hours: int, *, percent=120,
                      minimum_percent=20, eligible=False,
                      days_in_period: int | None = None, threshold_hours=150,
                      benefit_floor_grosze: int | None = None) -> int:
    """Return a monthly/per-period stipend rounded up to 10 grosze.

    For a partial month apply the /30 daily factor after determining the
    monthly amount, as set out in Art. 237(1)(2) and (3).
    A consciously entered zero hours yields zero, rather than the minimum.
    """
    if hours < 0:
        raise ValueError("Liczba godzin nie może być ujemna.")
    if threshold_hours <= 0:
        raise ValueError("Próg godzin musi być dodatni.")
    if days_in_period is not None and not 0 <= days_in_period <= 31:
        raise ValueError("Liczba dni okresu jest nieprawidłowa.")
    if hours == 0 or (days_in_period is not None and days_in_period == 0):
        return 0
    benefit = Decimal(int(benefit_grosze))
    monthly = benefit * dec(percent) / Decimal(100)
    if hours < threshold_hours:
        monthly = monthly * Decimal(hours) / Decimal(threshold_hours)
    minimum = benefit * dec(minimum_percent) / Decimal(100)
    monthly = max(monthly, minimum)
    if eligible:
        monthly = max(monthly, Decimal(int(benefit_floor_grosze if benefit_floor_grosze is not None else benefit)))
    if days_in_period is not None:
        monthly = monthly * Decimal(days_in_period) / Decimal(30)
    amount = int(monthly.to_integral_value(rounding=ROUND_CEILING))
    return ((amount + 9) // 10) * 10


def contribution_for_person(stipend_grosze: int, rate_percent) -> int:
    """Calculate one participant's contribution, rounded to the nearest cent."""
    return round_grosze(Decimal(int(stipend_grosze)) * dec(rate_percent) / Decimal(100))


def internship_stipend(benefit_grosze: int, weekly_hours, weekly_limit: int, *,
                       percent, days_in_period: int | None = None) -> int:
    """Plan stażu o stałym wymiarze, art. 118, 235, 237 i 254 ustawy."""
    monthly = internship_monthly_stipend(benefit_grosze, weekly_hours, weekly_limit, percent=percent)
    return internship_period_stipend(monthly, days_in_period)


def internship_monthly_stipend(benefit_grosze: int, weekly_hours, weekly_limit: int, *, percent) -> Fraction:
    hours, rate = dec(weekly_hours), dec(percent)
    valid_limit = weekly_limit in (INTERNSHIP_REDUCED_HOURS, INTERNSHIP_STANDARD_HOURS)
    if not valid_limit or not INTERNSHIP_MIN_HOURS <= hours <= weekly_limit:
        raise ValueError(f"Wymiar stażu musi mieścić się między {INTERNSHIP_MIN_HOURS} godzinami "
                         "a właściwym maksimum tygodniowym.")
    if benefit_grosze < 0 or rate <= 0:
        raise ValueError("Sprawdź kwotę podstawowego zasiłku i wskaźnik stypendium stażowego.")
    return benefit_grosze * Fraction(rate) * Fraction(hours) / (100 * weekly_limit)


def internship_period_stipend(monthly: Fraction, days_in_period: int | None, *,
                              benefit_periods: tuple[tuple[int | None, int], ...] = ()) -> int:
    """Art. 234 ust. 3 i art. 235. Minimum porównuje się dla tego samego okresu."""
    def share(days):
        return Fraction(1) if days is None else Fraction(days, 30)

    if days_in_period is not None and not 1 <= days_in_period <= 30:
        raise ValueError("Liczba dni niepełnego miesiąca musi mieścić się od 1 do 30.")
    base = monthly * share(days_in_period)
    adjustment = sum(max(floor - monthly, 0) * share(days)
                     for days, floor in benefit_periods)
    total_benefit = sum(floor * share(days) for days, floor in benefit_periods)
    amount = max(base + adjustment, total_benefit)
    return ceil(amount / 10) * 10


def calculate_group(stipend_grosze: int, count: int, rates: dict) -> dict:
    """Calculate separately-rounded employer ZUS contributions for a group."""
    if count < 0:
        raise ValueError("Liczba osób w grupie nie może być ujemna.")
    mapping = {
        "pension_percent": "pension_grosze",
        "disability_percent": "disability_grosze",
        "accident_percent": "accident_grosze",
    }
    result = {key: None for key in mapping.values()}
    for rate_key, amount_key in mapping.items():
        if rate_key in rates:
            per_person = contribution_for_person(stipend_grosze, rates[rate_key]["value"])
            result[amount_key] = per_person * count
    result["zus_grosze"] = (sum(result.values()) if all(v is not None for v in result.values()) else None)
    return result


def training_period(month_start: date, month_end: date, start: date, end: date) -> tuple[date, date, int]:
    """Inclusive overlap of a training period and one calendar month."""
    period_start, period_end = max(month_start, start), min(month_end, end)
    days = max(0, (period_end - period_start).days + 1)
    return period_start, period_end, days
