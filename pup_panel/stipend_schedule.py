"""Miesięczne listy wypłat przypisane do umowy stażowej."""

from calendar import monthrange
from datetime import date, timedelta


LIST_DAYS_SETTING = "stipend_list_days"
DEFAULT_LIST_DAYS = 20
INTERNSHIP_LAYOUT = "stipends"
TRAINING_LAYOUT = "training_stipends"
STIPEND_LAYOUTS = (INTERNSHIP_LAYOUT, TRAINING_LAYOUT)
EARLIEST_STIPEND_DATE = "2025-06-01"
LATEST_STIPEND_DATE = "2099-12-31"


def stipend_months(agreement):
    start, end = agreement["starts_on"], agreement["ends_on"]
    if not start or not end:
        return []
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    return [f"{year:04d}-{month + 1:02d}"
            for index in range(first.year * 12 + first.month - 1, last.year * 12 + last.month)
            for year, month in [divmod(index, 12)]]


def stipend_due(entry, days):
    if entry.get("payment_override"):
        return date.fromisoformat(entry["payment_override"])
    year, month = map(int, entry["month"].split("-"))
    return date(year, month, monthrange(year, month)[1]) + timedelta(days=days)


def active_stipend_lists(agreement):
    start, end = agreement["starts_on"], agreement["ends_on"]
    if not start or not end:
        return []
    return [entry for entry in agreement["lists"] if start[:7] <= entry["month"] <= end[:7]]
