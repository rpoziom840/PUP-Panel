"""Podział planowanego zaangażowania na miesiące refundacji wynagrodzeń."""

from calendar import monthrange
from datetime import date, timedelta
import re


REFUND_MONTHS_MIN = 3
REFUND_MONTHS_MAX = 6
DEFAULT_DEADLINE_DAYS = 20
FILING_DAYS_SETTING = "refund_filing_days"
PAYMENT_DAYS_SETTING = "refund_payment_days"
# Zweryfikowane kwoty w groszach: Dz.U. 2024 poz. 1362, 2025 poz. 1242 i 2026 poz. 1213.
MINIMUM_WAGE = {2025: 466600, 2026: 480600, 2027: 495000}


def parse_refund_period(text):
    raw = text.strip()
    if not raw:
        return None, None
    part = r"(?:\d{2}\.\d{2}\.\d{4}|\d{4}-\d{2}-\d{2})"
    match = re.fullmatch(rf"({part})\s*(?:–|—|-|\bdo\b)\s*({part})", raw)
    if not match:
        raise ValueError("Wybierz datę od i do w kalendarzu okresu refundacji.")
    dates = []
    for value in match.groups():
        if "." in value:
            day, month, year = value.split(".")
            value = f"{year}-{month}-{day}"
        dates.append(date.fromisoformat(value))
    start, end = dates
    if end < start:
        raise ValueError("Koniec okresu refundacji nie może poprzedzać początku.")
    return start.isoformat(), end.isoformat()


def display_refund_period(agreement):
    if agreement.get("starts_on") and agreement.get("ends_on"):
        start = date.fromisoformat(agreement["starts_on"])
        end = date.fromisoformat(agreement["ends_on"])
        return f"{start:%d.%m.%Y} – {end:%d.%m.%Y}"
    return agreement.get("term", "")


def refund_month_in_period(month, starts_on, ends_on):
    return not (month and starts_on and ends_on) or starts_on[:7] <= month <= ends_on[:7]


def split_refund_tranches(agreement):
    active, outside = [], []
    for tranche in agreement["tranches"]:
        target = active if refund_month_in_period(tranche["refund_month"], agreement["starts_on"],
                                                  agreement["ends_on"]) else outside
        target.append(tranche)
    return active, outside


def refund_end(start, months):
    year, month = divmod(start.year * 12 + start.month - 1 + months, 12)
    month += 1
    last_day = monthrange(year, month)[1]
    if start.day > last_day:
        return date(year, month, last_day)
    return date(year, month, start.day) - timedelta(days=1)


def missing_wage_years(start, end):
    return [year for year in range(start.year, end.year + 1) if year not in MINIMUM_WAGE]


def planned_refund_tranches(rate_grosze, starts_on, months):
    """Pełne miesiące mają stawkę umowną, a graniczne dzielą pozostałą część planu."""
    if months is not None and not REFUND_MONTHS_MIN <= months <= REFUND_MONTHS_MAX:
        raise ValueError(f"Wpisz liczbę miesięcy refundacji od {REFUND_MONTHS_MIN} do {REFUND_MONTHS_MAX}.")
    if rate_grosze is None or not starts_on or months is None:
        return []
    start = date.fromisoformat(starts_on)
    end = refund_end(start, months)
    for year in range(start.year, end.year + 1):
        minimum = MINIMUM_WAGE.get(year)
        if minimum is not None and rate_grosze > minimum:
            raise ValueError(f"Stawka refundacji przekracza minimalne wynagrodzenie w {year} r. ({minimum // 100} zł).")
    rows = []
    covered_days = []
    for index in range(start.year * 12 + start.month - 1, end.year * 12 + end.month):
        year, month = divmod(index, 12)
        month += 1
        first = date(year, month, 1)
        last = date(year, month, monthrange(year, month)[1])
        period_end = min(last, end)
        covered_days.append((period_end - max(first, start)).days + 1)
        rows.append({"refund_month": f"{year:04d}-{month:02d}", "amount_grosze": rate_grosze,
                     "period_end": period_end.isoformat()})
    if len(rows) > months:
        # Krótszy okres brzegowy liczymy po stawce dziennej. Drugi domyka
        # stawkę miesiąca umownego, żeby nie przekroczyć zaangażowania.
        short, other = (0, -1) if covered_days[0] < covered_days[-1] else (-1, 0)
        amount = (rate_grosze * covered_days[short] + 15) // 30
        rows[short]["amount_grosze"] = amount
        rows[other]["amount_grosze"] = rate_grosze - amount
    return rows


def refund_deadlines(tranche, agreement_end, filing_days, payment_days):
    period_end = tranche.get("period_end")
    month = tranche.get("refund_month")
    if not period_end and month:
        year, month_number = map(int, month.split("-"))
        last_day = date(year, month_number, monthrange(year, month_number)[1]).isoformat()
        period_end = agreement_end if agreement_end and agreement_end[:7] == month else last_day
    filing = date.fromisoformat(period_end) + timedelta(days=filing_days) if period_end else None
    submitted = tranche.get("correction_on") or tranche.get("submitted_on")
    payment_base = date.fromisoformat(submitted) if submitted else filing
    payment = payment_base + timedelta(days=payment_days) if payment_base else None
    return filing, payment


def paid_refund_amount(tranche):
    if not tranche.get("paid"):
        return 0
    amount = tranche.get("paid_amount_grosze")
    return amount if amount is not None else tranche.get("amount_grosze") or 0
