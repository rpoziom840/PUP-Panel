"""Lokalny planer kosztów stypendium szkoleniowego.

Obliczenia zapisują kwoty w groszach. Składki ZUS i niepełne miesiące celowo
pozostają nieobliczone, dopóki użytkownik nie zatwierdzi właściwych reguł.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal, ROUND_CEILING
import json
import sqlite3
import shutil

from PySide6.QtCore import QDate, QSignalBlocker, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView, QCalendarWidget, QComboBox, QDateEdit, QDialog,
    QDialogButtonBox, QFormLayout, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMessageBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem,
    QScrollArea, QToolButton, QVBoxLayout, QWidget,
)

from .app_profile import settings as profile_settings
from .funds import database_path
from .official_stipend_rates import OFFICIAL_STIPEND_RATES, OFFICE_ACCIDENT_RATE, PREVIOUS_ACCIDENT_NOTE, VERIFIED_ON
from .report_export import ReportColumn, TableReport, export_report_file, format_amount
from .stipend_engine import (
    calculate_group, contribution_for_person, stipend_for_person, training_period,
)

ACCENT = "#3984DD"
PANEL = "#151F2E"
RAIL = "#192537"
STROKE = "#29394D"
TEXT = "#E8EEF5"
MUTED = "#9BAEC3"
GOOD = "#68D5A5"
WARN = "#F0B467"
BAD = "#E57373"

RATE_LABELS = {
    "benefit_grosze": "Podstawowa kwota zasiłku (zł)",
    "benefit_after_90_grosze": "Podstawowa kwota zasiłku po pierwszych 90 dniach (zł)",
    "benefit_increased_grosze": "Podwyższona kwota zasiłku (zł)",
    "benefit_increased_after_90_grosze": "Podwyższona kwota zasiłku po pierwszych 90 dniach (zł)",
    "training_percent": "Stypendium szkoleniowe (% zasiłku)",
    "training_amount_grosze": "Kwota stypendium szkoleniowego (zł)",
    "internship_percent": "Stypendium stażowe (% zasiłku)",
    "internship_amount_grosze": "Kwota stypendium stażowego (zł)",
    "training_min_percent": "Minimalne stypendium szkoleniowe (% zasiłku)",
    "training_min_hours": "Miesięczny próg godzin szkolenia (godz.)",
    "pension_percent": "Składka emerytalna (%)",
    "disability_percent": "Składka rentowa (%)",
    "accident_percent": "Składka wypadkowa (%)",
}

RATE_UNITS = {
    "benefit_grosze": "zł",
    "benefit_after_90_grosze": "zł",
    "benefit_increased_grosze": "zł",
    "benefit_increased_after_90_grosze": "zł",
    "training_amount_grosze": "zł",
    "internship_amount_grosze": "zł",
    "training_percent": "%",
    "internship_percent": "%",
    "training_min_percent": "%",
    "training_min_hours": "godz.",
    "pension_percent": "%",
    "disability_percent": "%",
    "accident_percent": "%",
}
RATE_STATUSES = ("Zatwierdzona", "W edycji", "Archiwalna")
CALCULATION_TABLES = {"training": "stipend_calculations", "internship": "stipend_internship_calculations"}
POLISH_MONTHS = ("", "stycznia", "lutego", "marca", "kwietnia", "maja", "czerwca",
                 "lipca", "sierpnia", "września", "października", "listopada", "grudnia")


def ceil_to_ten_groszy(amount_grosze: int) -> int:
    """Art. 254: kwoty świadczeń zaokrągla się w górę do 10 groszy."""
    return ((int(amount_grosze) + 9) // 10) * 10


def training_month_stipend(benefit_grosze: int, hours: int, *, eligible_for_benefit=False,
                          training_percent=Decimal("120"), minimum_percent=Decimal("20")) -> int:
    """Backward-compatible wrapper around the pure calculation engine."""
    return stipend_for_person(benefit_grosze, hours, eligible=eligible_for_benefit,
                              percent=training_percent, minimum_percent=minimum_percent)


def months_between(start: date, end: date):
    if end < start:
        raise ValueError("Data zakończenia nie może poprzedzać daty rozpoczęcia.")
    year, month = start.year, start.month
    polish_months = ("", "styczeń", "luty", "marzec", "kwiecień", "maj", "czerwiec",
                     "lipiec", "sierpień", "wrzesień", "październik", "listopad", "grudzień")
    while (year, month) <= (end.year, end.month):
        month_start = date(year, month, 1)
        if month == 12:
            next_month = date(year + 1, 1, 1)
        else:
            next_month = date(year, month + 1, 1)
        month_end = date.fromordinal(next_month.toordinal() - 1)
        period_start, period_end, days = training_period(month_start, month_end, start, end)
        yield {"key": f"{year:04d}-{month:02d}", "label": f"{polish_months[month]} {year}",
               "year": year, "full_month": start <= month_start and end >= month_end,
               "period_start": period_start.isoformat(), "period_end": period_end.isoformat(),
               "days": days}
        if month == 12:
            year, month = year + 1, 1
        else:
            month += 1


class StipendStore:
    """Dodatkowe tabele kalkulatora w tej samej lokalnej bazie SQLite."""
    def __init__(self, path=None):
        self.path = path or database_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        backup_needed=False
        if self.path.is_file():
            check=sqlite3.connect(self.path)
            try:
                tables={row[0] for row in check.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "stipend_calculations" in tables:
                    columns={row[1] for row in check.execute("PRAGMA table_info(stipend_calculations)")}
                    backup_needed=not {"version_no","previous_id","engine_version"}.issubset(columns)
            finally: check.close()
        if backup_needed:
            backup=self.path.with_name(self.path.name + ".pre-0.3.4.bak")
            if not backup.exists(): shutil.copy2(self.path,backup)
        with self.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS stipend_rates (
                id INTEGER PRIMARY KEY, key TEXT NOT NULL, value TEXT NOT NULL,
                valid_from TEXT NOT NULL, valid_to TEXT, legal_basis TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'Wprowadzono ręcznie',
                status TEXT NOT NULL DEFAULT 'Zatwierdzona', updated_at TEXT,
                UNIQUE(key, valid_from))""")
            columns = {row[1] for row in db.execute("PRAGMA table_info(stipend_rates)")}
            if "source" not in columns:
                db.execute("ALTER TABLE stipend_rates ADD COLUMN source TEXT NOT NULL DEFAULT 'Wprowadzono ręcznie'")
            if "status" not in columns:
                db.execute("ALTER TABLE stipend_rates ADD COLUMN status TEXT NOT NULL DEFAULT 'Zatwierdzona'")
            if "updated_at" not in columns:
                db.execute("ALTER TABLE stipend_rates ADD COLUMN updated_at TEXT")
            if "unit" not in columns:
                db.execute("ALTER TABLE stipend_rates ADD COLUMN unit TEXT NOT NULL DEFAULT 'inne'")
            if "requires_review" not in columns:
                db.execute("ALTER TABLE stipend_rates ADD COLUMN requires_review INTEGER NOT NULL DEFAULT 0")
            if "approved_snapshot" not in columns:
                db.execute("ALTER TABLE stipend_rates ADD COLUMN approved_snapshot TEXT")
            if "display_name" not in columns:
                db.execute("ALTER TABLE stipend_rates ADD COLUMN display_name TEXT NOT NULL DEFAULT ''")
            for key, unit in RATE_UNITS.items():
                db.execute("UPDATE stipend_rates SET unit=? WHERE key=? AND unit='inne'", (unit, key))
                if unit == "%":
                    db.execute("UPDATE stipend_rates SET requires_review=1 WHERE key=? AND CAST(value AS REAL)>1000", (key,))
            db.execute("UPDATE stipend_rates SET updated_at=created_at WHERE updated_at IS NULL")
            db.execute("UPDATE stipend_rates SET status='W edycji' WHERE status NOT IN ('Zatwierdzona','W edycji','Archiwalna')")
            db.execute("""CREATE TABLE IF NOT EXISTS stipend_rate_versions (
                id INTEGER PRIMARY KEY, source_rate_id INTEGER NOT NULL, key TEXT NOT NULL,
                value TEXT NOT NULL, unit TEXT NOT NULL, valid_from TEXT NOT NULL, valid_to TEXT,
                legal_basis TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT,
                source TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'Archiwalna',
                requires_review INTEGER NOT NULL DEFAULT 0, display_name TEXT NOT NULL DEFAULT '')""")
            version_columns={row[1] for row in db.execute("PRAGMA table_info(stipend_rate_versions)")}
            if "display_name" not in version_columns:
                db.execute("ALTER TABLE stipend_rate_versions ADD COLUMN display_name TEXT NOT NULL DEFAULT ''")
            for table in CALCULATION_TABLES.values():
                db.execute(f"""CREATE TABLE IF NOT EXISTS {table} (
                    id INTEGER PRIMARY KEY, title TEXT NOT NULL, start_date TEXT NOT NULL,
                    end_date TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL, version_no INTEGER NOT NULL DEFAULT 1,
                    previous_id INTEGER, engine_version TEXT NOT NULL DEFAULT '0.3.5')""")
            calculation_columns={row[1] for row in db.execute("PRAGMA table_info(stipend_calculations)")}
            for name,declaration in (("version_no","INTEGER NOT NULL DEFAULT 1"),("previous_id","INTEGER"),("engine_version","TEXT NOT NULL DEFAULT '0.3.5'")):
                if name not in calculation_columns:
                    db.execute(f"ALTER TABLE stipend_calculations ADD COLUMN {name} {declaration}")
            db.execute("UPDATE stipend_rates SET status='Archiwalna',updated_at=? WHERE status='Zatwierdzona' AND valid_to IS NOT NULL AND valid_to<?",
                       (date.today().isoformat(),date.today().isoformat()))
            if path is None:
                self._install_official_rates(db)

    def _install_official_rates(self, db):
        today = date.today().isoformat()
        entries = []
        for rate in OFFICIAL_STIPEND_RATES:
            if rate.requires_review:
                status = "W edycji"
            else:
                status = "Archiwalna" if rate.valid_to and rate.valid_to < today else "Zatwierdzona"
            entries.append((rate.key, rate.value, rate.valid_from, rate.valid_to, rate.legal_basis,
                            rate.source, status, RATE_UNITS[rate.key], rate.requires_review))

        # Sprawdź również zatwierdzoną wersję stawki, która jest teraz edytowana.
        for entry in self._prepare_rate_entries(entries):
            key, _, valid_from, valid_to, *_ = entry
            existing = db.execute("""
                WITH snapshots AS (
                    SELECT CASE WHEN json_valid(approved_snapshot) THEN approved_snapshot END AS data
                    FROM stipend_rates WHERE approved_snapshot IS NOT NULL
                ), periods AS (
                    SELECT key, valid_from, valid_to FROM stipend_rates
                    UNION ALL SELECT key, valid_from, valid_to FROM stipend_rate_versions
                    UNION ALL SELECT json_extract(data, '$.key'), json_extract(data, '$.valid_from'),
                                     json_extract(data, '$.valid_to') FROM snapshots
                )
                SELECT 1 FROM periods WHERE key=? AND COALESCE(valid_to,'9999-12-31')>=?
                    AND COALESCE(?,'9999-12-31')>=valid_from LIMIT 1
                """, (key, valid_from, valid_to)).fetchone()
            if existing is None:
                self._insert_rate(db, entry, VERIFIED_ON)
            elif (key, valid_from, valid_to) == (OFFICE_ACCIDENT_RATE.key, OFFICE_ACCIDENT_RATE.valid_from,
                                                OFFICE_ACCIDENT_RATE.valid_to) and not entry[8]:
                self._approve_bundled_accident_draft(db, entry, today)

    @staticmethod
    def _approve_bundled_accident_draft(db, entry, today):
        key, value, start, end, legal_basis, source, status, unit, *_ = entry
        db.execute("""
            UPDATE stipend_rates AS draft SET legal_basis=?, status=?, requires_review=0, updated_at=?
            WHERE key=? AND value=? AND valid_from=? AND valid_to=? AND unit=? AND source=?
              AND legal_basis=? AND status='W edycji' AND requires_review=1 AND approved_snapshot IS NULL
              AND created_at=? AND updated_at=created_at AND COALESCE(display_name, '')=''
              AND NOT EXISTS (
                SELECT 1 FROM stipend_rates AS other WHERE other.key=draft.key AND other.id<>draft.id
                  AND (other.status IN ('Zatwierdzona','Archiwalna') OR other.approved_snapshot IS NOT NULL)
                  AND COALESCE(other.valid_to,'9999-12-31')>=draft.valid_from AND other.valid_from<=draft.valid_to
              ) AND NOT EXISTS (
                SELECT 1 FROM stipend_rate_versions AS history WHERE history.key=draft.key
                  AND COALESCE(history.valid_to,'9999-12-31')>=draft.valid_from AND history.valid_from<=draft.valid_to
              )
        """, (legal_basis, status, today, key, value, start, end, unit, source, PREVIOUS_ACCIDENT_NOTE, VERIFIED_ON))

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path)
        try:
            with db:
                yield db
        finally:
            db.close()

    def rates(self):
        with self.connection() as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(
                "SELECT * FROM stipend_rates ORDER BY key, valid_from DESC, id DESC")]

    def rate_history(self):
        with self.connection() as db:
            db.row_factory = sqlite3.Row
            current = [dict(row) for row in db.execute("SELECT * FROM stipend_rates")]
            previous = [dict(row) for row in db.execute("SELECT * FROM stipend_rate_versions")]
        return sorted(current + previous, key=lambda row: (row["key"], row["valid_from"], row.get("id", 0)), reverse=True)

    def add_rate(self, key, value, valid_from, valid_to, legal_basis="", *, source="Wprowadzono ręcznie",
                 status="W edycji", unit=None, requires_review=False, display_name=""):
        self.add_rates([(key, value, valid_from, valid_to, legal_basis, source, status, unit, requires_review, display_name)])

    @staticmethod
    def _prepare_rate_entries(entries):
        prepared = []
        for entry in entries:
            key, value, valid_from, valid_to, legal_basis, source, status = entry[:7]
            unit = entry[7] if len(entry) > 7 and entry[7] else RATE_UNITS.get(key, "inne")
            requires_review = bool(entry[8]) if len(entry) > 8 else False
            display_name = str(entry[9]).strip() if len(entry) > 9 else ""
            if not key or (key not in RATE_LABELS and not key.startswith("custom:")):
                raise ValueError("Wybierz prawidłową nazwę wskaźnika.")
            if status not in RATE_STATUSES:
                raise ValueError("Nieprawidłowy status wskaźnika.")
            if key in RATE_UNITS and unit != RATE_UNITS[key]:
                requires_review = True
            parsed = Decimal(str(value).replace(",", "."))
            if not parsed.is_finite() or parsed < 0:
                raise ValueError("Wskaźnik musi być nieujemną liczbą.")
            if unit == "%" and parsed > Decimal("1000"):
                requires_review = True
            date.fromisoformat(valid_from)
            if valid_to:
                date.fromisoformat(valid_to)
                if valid_to < valid_from:
                    raise ValueError("Koniec obowiązywania nie może poprzedzać początku.")
            stored = str(int((parsed * 100).to_integral_value())) if RATE_UNITS.get(key) == "zł" else str(parsed)
            prepared.append((key, stored, valid_from, valid_to or None, legal_basis.strip(), source.strip(), status, unit, int(requires_review), display_name))
        prepared.sort(key=lambda row: (row[0], row[2]))
        for previous, current in zip(prepared, prepared[1:]):
            if previous[0] == current[0] and (previous[3] is None or previous[3] >= current[2]):
                raise ValueError("Okresy obowiązywania w importowanych wierszach nakładają się.")
        return prepared

    @staticmethod
    def _insert_rate(db, entry, stamp):
        key, value, valid_from, valid_to, legal_basis, source, status, unit, requires_review, display_name = entry
        db.execute("""INSERT INTO stipend_rates(key,value,valid_from,valid_to,legal_basis,created_at,source,
                       status,updated_at,unit,requires_review,display_name) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (key, value, valid_from, valid_to, legal_basis, stamp, source, status, stamp, unit,
                    requires_review, display_name))

    def add_rates(self, entries):
        """Zapisuje import w jednej transakcji; konflikt wycofuje wszystkie wiersze."""
        prepared = self._prepare_rate_entries(entries)
        with self.connection() as db:
            for entry in prepared:
                key, _, valid_from, valid_to, _, _, status, _, requires_review, _ = entry
                stamp = datetime.now().isoformat(timespec="seconds")
                overlaps = list(db.execute(
                    "SELECT id,valid_from,valid_to FROM stipend_rates WHERE key=? AND "
                    "status IN ('Zatwierdzona','Archiwalna') AND COALESCE(valid_to,'9999-12-31')>=? AND COALESCE(?,'9999-12-31')>=valid_from "
                    "ORDER BY valid_from", (key, valid_from, valid_to))) if status == "Zatwierdzona" else []
                for existing_id, old_start, old_end in overlaps:
                    if status == "Zatwierdzona" and old_start < valid_from and old_end is None:
                        previous_day = date.fromisoformat(valid_from).toordinal() - 1
                        db.execute("UPDATE stipend_rates SET valid_to=?,status='Archiwalna',updated_at=? WHERE id=?",
                                   (date.fromordinal(previous_day).isoformat(), stamp, existing_id))
                        continue
                    raise ValueError("Okres obowiązywania nakłada się na istniejący wpis tego wskaźnika.")
                if status == "Zatwierdzona" and requires_review:
                    raise ValueError("Wskaźnik wymaga weryfikacji jednostki lub wartości; nie można go zatwierdzić.")
                if status == "Zatwierdzona":
                    history_conflict = db.execute("SELECT 1 FROM stipend_rate_versions WHERE key=? AND COALESCE(valid_to,'9999-12-31')>=? AND COALESCE(?,'9999-12-31')>=valid_from LIMIT 1", (key, valid_from, valid_to)).fetchone()
                    if history_conflict:
                        raise ValueError("Okres obowiązywania nakłada się na stawkę archiwalną. Skoryguj zakres dat.")
                self._insert_rate(db, entry, stamp)

    def set_rate_status(self, rate_id, status):
        if status not in RATE_STATUSES:
            raise ValueError("Nieprawidłowy status wskaźnika.")
        with self.connection() as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM stipend_rates WHERE id=?", (rate_id,)).fetchone()
            if not row:
                raise ValueError("Nie znaleziono wskaźnika.")
            now = datetime.now().isoformat(timespec="seconds")
            snapshot = row["approved_snapshot"]
            if status == "W edycji" and row["status"] == "Zatwierdzona":
                snapshot = json.dumps({key: row[key] for key in ("key", "value", "unit", "valid_from", "valid_to", "legal_basis", "created_at", "updated_at", "source", "requires_review", "display_name")}, ensure_ascii=False)
            if status == "Zatwierdzona":
                if row["status"] != "W edycji":
                    raise ValueError("Najpierw zmień status na „W edycji”.")
                if row["unit"] != RATE_UNITS.get(row["key"], row["unit"]):
                    raise ValueError("Jednostka nie pasuje do rodzaju wskaźnika.")
                if row["requires_review"]:
                    raise ValueError("Ten wpis wymaga weryfikacji; popraw jednostkę lub wartość przed zatwierdzeniem.")
                try:
                    Decimal(row["value"])
                    date.fromisoformat(row["valid_from"])
                    if row["valid_to"] and row["valid_to"] < row["valid_from"]:
                        raise ValueError("Data końcowa nie może poprzedzać początkowej.")
                except (ValueError, ArithmeticError) as error:
                    raise ValueError(f"Nieprawidłowa wartość lub okres: {error}") from error
                overlapping = list(db.execute("SELECT id,valid_from,valid_to FROM stipend_rates WHERE key=? AND id<>? AND status='Zatwierdzona' AND COALESCE(valid_to,'9999-12-31')>=? AND COALESCE(?,'9999-12-31')>=valid_from",
                    (row["key"], rate_id, row["valid_from"], row["valid_to"])))
                for other_id, other_start, other_end in overlapping:
                    if other_start < row["valid_from"]:
                        previous_day = date.fromordinal(date.fromisoformat(row["valid_from"]).toordinal() - 1).isoformat()
                        db.execute("UPDATE stipend_rates SET valid_to=?,status='Archiwalna',updated_at=? WHERE id=?",
                                   (previous_day, now, other_id))
                    else:
                        raise ValueError("Okres obowiązywania nakłada się na zatwierdzoną stawkę. Skoryguj datę rozpoczęcia nowej wersji.")
                conflicts = db.execute("SELECT id FROM stipend_rates WHERE key=? AND id<>? AND status='Archiwalna' AND COALESCE(valid_to,'9999-12-31')>=? AND COALESCE(?,'9999-12-31')>=valid_from", (row["key"], rate_id, row["valid_from"], row["valid_to"])).fetchone()
                if conflicts:
                    raise ValueError("Okres obowiązywania nakłada się na archiwalną stawkę. Skoryguj zakres dat.")
                if snapshot:
                    old = json.loads(snapshot)
                    old_to = old["valid_to"]
                    if old_to is None and old["valid_from"] < row["valid_from"]:
                        old_to = date.fromordinal(date.fromisoformat(row["valid_from"]).toordinal()-1).isoformat()
                    db.execute("INSERT INTO stipend_rate_versions(source_rate_id,key,value,unit,valid_from,valid_to,legal_basis,created_at,updated_at,source,status,requires_review,display_name) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                               (rate_id, old["key"], old["value"], old["unit"], old["valid_from"], old_to, old["legal_basis"], old["created_at"], now, old["source"], "Archiwalna", old["requires_review"], old.get("display_name", "")))
                history_conflict = db.execute("SELECT 1 FROM stipend_rate_versions WHERE key=? AND source_rate_id<>? AND COALESCE(valid_to,'9999-12-31')>=? AND COALESCE(?,'9999-12-31')>=valid_from LIMIT 1", (row["key"], rate_id, row["valid_from"], row["valid_to"])).fetchone()
                if history_conflict:
                    raise ValueError("Okres obowiązywania nakłada się na stawkę archiwalną. Skoryguj zakres dat.")
                db.execute("UPDATE stipend_rates SET status=?,approved_snapshot=NULL,updated_at=? WHERE id=?", (status, now, rate_id))
                return
            if status == "Archiwalna" and row["status"] == "W edycji" and snapshot:
                old = json.loads(snapshot)
                db.execute("INSERT INTO stipend_rate_versions(source_rate_id,key,value,unit,valid_from,valid_to,legal_basis,created_at,updated_at,source,status,requires_review,display_name) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (rate_id, old["key"], old["value"], old["unit"], old["valid_from"], old["valid_to"], old["legal_basis"], old["created_at"], now, old["source"], "Archiwalna", old["requires_review"], old.get("display_name", "")))
            db.execute("UPDATE stipend_rates SET status=?,approved_snapshot=?,updated_at=? WHERE id=?", (status, snapshot, now, rate_id))

    def update_draft(self, rate_id, *, key, value, unit, valid_from, valid_to, requires_review=False, display_name="", legal_basis=None, source=None):
        if not key or (key not in RATE_LABELS and not key.startswith("custom:")):
            raise ValueError("Wybierz prawidłowy wskaźnik.")
        if unit != RATE_UNITS.get(key, unit):
            requires_review = True
        parsed=Decimal(str(value).replace(",", "."))
        if not parsed.is_finite() or parsed < 0: raise ValueError("Wartość musi być nieujemną liczbą.")
        if unit=="%" and parsed>Decimal("1000"): requires_review=True
        stored = str(int((parsed * 100).to_integral_value())) if RATE_UNITS.get(key) == "zł" else str(parsed)
        date.fromisoformat(valid_from)
        if valid_to:
            date.fromisoformat(valid_to)
            if valid_to < valid_from: raise ValueError("Data końcowa nie może poprzedzać początkowej.")
        with self.connection() as db:
            assignments = ["key=?", "value=?", "unit=?", "valid_from=?", "valid_to=?", "requires_review=?", "display_name=?", "updated_at=?"]
            values = [key, stored, unit, valid_from, valid_to or None, int(bool(requires_review)), display_name.strip(), datetime.now().isoformat(timespec="seconds")]
            if legal_basis is not None: assignments.append("legal_basis=?"); values.append(legal_basis.strip())
            if source is not None: assignments.append("source=?"); values.append(source.strip())
            values.append(rate_id)
            cur = db.execute(f"UPDATE stipend_rates SET {','.join(assignments)} WHERE id=? AND status='W edycji'", values)
            if cur.rowcount != 1: raise ValueError("Pola można edytować wyłącznie dla wpisu „W edycji”.")

    def cancel_rate_edit(self, rate_id):
        with self.connection() as db:
            row = db.execute("SELECT approved_snapshot,status FROM stipend_rates WHERE id=?", (rate_id,)).fetchone()
            if not row or row[1] != "W edycji": raise ValueError("Nie znaleziono wpisu roboczego.")
            now = datetime.now().isoformat(timespec="seconds")
            if row[0]:
                old = json.loads(row[0])
                db.execute("UPDATE stipend_rates SET key=?,value=?,unit=?,valid_from=?,valid_to=?,legal_basis=?,created_at=?,updated_at=?,source=?,requires_review=?,display_name=?,status='Zatwierdzona',approved_snapshot=NULL WHERE id=?",
                           (old["key"],old["value"],old["unit"],old["valid_from"],old["valid_to"],old["legal_basis"],old["created_at"],now,old["source"],old["requires_review"],old.get("display_name", ""),rate_id))
            else:
                db.execute("UPDATE stipend_rates SET status='Archiwalna',updated_at=? WHERE id=?", (now, rate_id))

    def rates_for(self, day, *, planning_fallback=False):
        selected = {}
        approved = [row for row in self.rates() if row.get("status", "Zatwierdzona") == "Zatwierdzona" and not row.get("requires_review") and row.get("unit") == RATE_UNITS.get(row["key"], row.get("unit"))]
        for row in self.rates():
            if row.get("status") == "W edycji" and row.get("approved_snapshot"):
                try: snapshot = json.loads(row["approved_snapshot"])
                except (TypeError, json.JSONDecodeError): continue
                if not snapshot.get("requires_review") and snapshot.get("unit") == RATE_UNITS.get(snapshot["key"], snapshot.get("unit")):
                    approved.append(snapshot)
        with self.connection() as db:
            db.row_factory = sqlite3.Row
            archived = [dict(row) for row in db.execute("SELECT * FROM stipend_rate_versions WHERE status='Archiwalna' AND requires_review=0")]
            archived += [dict(row) for row in db.execute("SELECT * FROM stipend_rates WHERE status='Archiwalna' AND valid_to IS NOT NULL AND requires_review=0")]
        approved += [row for row in archived if row.get("unit") == RATE_UNITS.get(row["key"], row.get("unit"))]
        for row in sorted(approved, key=lambda item: (item["valid_from"], item.get("id", 0)), reverse=True):
            if row["key"] in selected or row["valid_from"] > day:
                continue
            if row["valid_to"] and row["valid_to"] < day:
                continue
            selected[row["key"]] = row
        if planning_fallback:
            for row in sorted(approved, key=lambda item: (item["valid_from"], item.get("id", 0)), reverse=True):
                if row["key"] not in selected and row["valid_from"] <= day:
                    selected[row["key"]] = row | {"estimated": True}
        return selected

    def calculations(self, *, kind="training"):
        table = CALCULATION_TABLES[kind]
        with self.connection() as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(f"SELECT id,title,start_date,end_date,updated_at,version_no,previous_id,engine_version FROM {table} ORDER BY updated_at DESC,id DESC")]

    def save_calculation(self, calculation_id, title, start, end, payload, *, kind="training"):
        table = CALCULATION_TABLES[kind]
        stamp = datetime.now().isoformat(timespec="seconds")
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        with self.connection() as db:
            version, previous_id = 1, None
            if calculation_id:
                previous = db.execute(f"SELECT id,version_no FROM {table} WHERE id=?", (calculation_id,)).fetchone()
                if previous:
                    previous_id, version = previous[0], int(previous[1] or 1) + 1
            cur = db.execute(f"INSERT INTO {table}(title,start_date,end_date,payload,created_at,updated_at,version_no,previous_id,engine_version) VALUES(?,?,?,?,?,?,?,?,?)",
                             (title, start, end, encoded, stamp, stamp, version, previous_id, str(payload.get("engine_version", "0.3.5"))))
            return cur.lastrowid

    def calculation(self, calculation_id, *, kind="training"):
        table = CALCULATION_TABLES[kind]
        with self.connection() as db:
            row = db.execute(f"SELECT payload FROM {table} WHERE id=?", (calculation_id,)).fetchone()
        return json.loads(row[0]) if row else None


def qdate_to_date(qdate):
    return date(qdate.year(), qdate.month(), qdate.day())


def display_date(value):
    return value.strftime("%d.%m.%Y")


class RatesDialog(QDialog):
    def __init__(self, parent, store):
        super().__init__(parent)
        self.store = store
        self.setWindowTitle("Stawki i wskaźniki — historia")
        self.resize(820, 480)
        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(("Wskaźnik", "Wartość", "Od", "Do", "Podstawa prawna"))
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        row = QGridLayout(); row.setHorizontalSpacing(10); row.setVerticalSpacing(6)
        self.key = QComboBox()
        for key, label in RATE_LABELS.items():
            self.key.addItem(label, key)
        self.value = QLineEdit(); self.value.setPlaceholderText("Wartość — zł albo %")
        self.start = QDateEdit(QDate.currentDate()); self.start.setCalendarPopup(True); self.start.setDisplayFormat("dd.MM.yyyy")
        self.end = QDateEdit(QDate.currentDate()); self.end.setCalendarPopup(True); self.end.setDisplayFormat("dd.MM.yyyy")
        self.start.setDateRange(QDate(1900,1,1), QDate(2099,12,31))
        self.end.setDateRange(self.start.date(), QDate(2099,12,31))
        self.start.dateChanged.connect(lambda value: self.end.setMinimumDate(value))
        self.no_end = QPushButton("Bez daty końcowej")
        self.no_end.setCheckable(True); self.no_end.setChecked(True)
        self.basis = QLineEdit(); self.basis.setPlaceholderText("Podstawa prawna")
        add = QPushButton("Dodaj historyczną stawkę")
        for column, label in enumerate(("Wskaźnik", "Wartość", "Obowiązuje od", "Obowiązuje do")):
            caption = QLabel(label); caption.setObjectName("mutedText"); row.addWidget(caption, 0, column)
        for column, widget in enumerate((self.key, self.value, self.start, self.end)):
            row.addWidget(widget, 1, column)
        row.addWidget(self.no_end, 2, 0)
        row.addWidget(QLabel("Podstawa prawna"), 2, 1)
        row.addWidget(self.basis, 2, 2)
        row.addWidget(add, 2, 3)
        layout.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("Zamknij")
        buttons.rejected.connect(self.reject); buttons.accepted.connect(self.accept); buttons.button(QDialogButtonBox.StandardButton.Close).clicked.connect(self.accept)
        layout.addWidget(buttons)
        add.clicked.connect(self.add_rate)
        self.no_end.toggled.connect(lambda checked: self.end.setEnabled(not checked))
        self.reload()

    def reload(self):
        rates = self.store.rates()
        self.table.setRowCount(len(rates))
        for r, item in enumerate(rates):
            values = (RATE_LABELS.get(item["key"], item["key"]), item["value"], item["valid_from"], item["valid_to"] or "bez końca", item["legal_basis"])
            for c, value in enumerate(values): self.table.setItem(r, c, QTableWidgetItem(str(value)))
        self.table.resizeRowsToContents()

    def add_rate(self):
        try:
            self.store.add_rate(self.key.currentData(), self.value.text(), self.start.date().toString("yyyy-MM-dd"),
                                "" if self.no_end.isChecked() else self.end.date().toString("yyyy-MM-dd"), self.basis.text())
        except (ValueError, sqlite3.Error) as error:
            QMessageBox.warning(self, "Nie dodano stawki", str(error)); return
        self.value.clear(); self.basis.clear(); self.reload()


class StipendPlannerPage(QWidget):
    def confirm_estimated_stipends(self, details):
        if not details:
            return True
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Wynik szacunkowy")
        dialog.setIcon(QMessageBox.Icon.Question)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText("Dla poniższych miesięcy nie ma zatwierdzonych stawek obejmujących okres obliczeń.")
        displayed = details[:4]
        if len(details) > len(displayed):
            dialog.setDetailedText("\n".join(details))
            displayed += [f"Pozostałe miesiące ({len(details) - len(displayed)}) są dostępne w szczegółach."]
        dialog.setInformativeText("\n".join(displayed) + "\n\nZapisać plan wypłat?")
        save = dialog.addButton("Zapisz plan", QMessageBox.ButtonRole.AcceptRole)
        cancel = dialog.addButton("Wróć do kalkulatora", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.setEscapeButton(cancel)
        dialog.exec()
        confirmed = dialog.clickedButton() is save
        dialog.deleteLater()
        return confirmed

    @staticmethod
    def estimated_stipend_details(month_rates, keys):
        details = []
        for month, rates in month_rates:
            values = []
            for key in keys:
                rate = rates.get(key)
                if rate is None or not rate.get("estimated"):
                    continue
                label = RATE_LABELS[key].rsplit(" (", 1)[0].lower()
                amount = (f"{format_amount(int(Decimal(rate['value'])))} zł" if key.endswith("_grosze")
                          else f"{rate['value'].replace('.', ',')} {RATE_UNITS[key]}")
                valid_to = rate.get("valid_to")
                expiry = f" (obowiązywała do {display_date(date.fromisoformat(valid_to))})" if valid_to else ""
                values.append(f"{label} {amount}{expiry}")
            if values:
                details.append(f"{month.capitalize()} – użyto wcześniejszych wartości: {', '.join(values)}.")
        return details

    def _action(self, text, icon_name):
        from pathlib import Path
        from PySide6.QtCore import QSize

        button = QToolButton()
        button.setText(text)
        button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        path = Path(__file__).parent / "assets" / "icons" / icon_name
        if path.is_file():
            button.setIcon(QIcon(str(path)))
        button.setIconSize(QSize(25, 25))
        button.setMinimumSize(74, 62)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setObjectName("toolbarTile")
        return button

    def _panel(self, title, name):
        box = QWidget(); box.setObjectName(name)
        box.setProperty("panel", True)
        layout = QVBoxLayout(box); layout.setContentsMargins(16, 13, 16, 13); layout.setSpacing(10)
        label = QLabel(title); label.setObjectName("sectionTitle"); label.setFixedHeight(label.sizeHint().height()); layout.addWidget(label, 0, Qt.AlignmentFlag.AlignTop)
        box.layout_widget = box_layout = QWidget(); box_layout.setObjectName(name + "Content")
        content = QVBoxLayout(box_layout); content.setContentsMargins(0, 0, 0, 0); content.setSpacing(8)
        layout.addWidget(box_layout, 1)
        return box

    def _summary_card(self, parent, title, accent, emphasis=False):
        card = QWidget(); card.setObjectName("costCard")
        card.setProperty("emphasis", emphasis)
        row = QHBoxLayout(card); row.setContentsMargins(13, 8, 13, 8)
        caption = QLabel(title); caption.setObjectName("costCaption")
        value = QLabel("—"); value.setObjectName("costValue"); value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row.addWidget(caption); row.addStretch(); row.addWidget(value)
        parent.layout().addWidget(card)
        return value

    def go_back(self):
        if self.back:
            self.back()

    def show_rate_register(self):
        from .stipend_rates import StipendRatesPage

        dialog = QDialog(self)
        dialog.setWindowTitle("Centralna baza stawek i wskaźników")
        dialog.resize(1080, 620)
        layout = QVBoxLayout(dialog)
        page = StipendRatesPage(store_path=self.store.path)
        page.back_tile.hide()
        layout.addWidget(page)
        dialog.exec()


class StipendTrainingPlanner(StipendPlannerPage):
    """Ekran planowania; nawigacja powrotna jest wstrzykiwana przez Panel."""
    def __init__(self, parent=None, *, back=None, store_path=None, agreement=None, engage=None):
        super().__init__(parent)
        self.store = StipendStore(store_path)
        self.back = back
        self.agreement, self.engage = agreement, engage
        self.calculation_id = None
        self.rate_snapshot_by_key = {}
        self.month_data = []
        self.last_calculation = None
        self._suspend_recalc = False
        self.setObjectName("stipendPlanner")
        root = QVBoxLayout(self); root.setContentsMargins(0, 0, 0, 0); root.setSpacing(12)

        top = QHBoxLayout(); top.setSpacing(10)
        self.back_button = self._action("Powrót", "back.svg")
        self.back_button.clicked.connect(self.go_back)
        top.addWidget(self.back_button)
        header_box = QVBoxLayout()
        heading = QLabel("Planowanie stypendium szkoleniowego"); heading.setObjectName("pageTitle")
        heading.setStyleSheet("font-size:25px;font-weight:650;")
        subtitle = QLabel("Szacowanie kosztów przed rozpoczęciem szkolenia"); subtitle.setObjectName("pageSubtitle")
        header_box.addWidget(heading); header_box.addWidget(subtitle)
        self.saved_combo = QComboBox(); self.saved_combo.setMinimumWidth(190); self.saved_combo.setMaximumWidth(260); self.saved_combo.setPlaceholderText("Otwórz kalkulację…")
        if self.agreement is not None:
            scope = QLabel(f"Nr umowy  {agreement['contract'] or '—'}")
            scope.setTextFormat(Qt.TextFormat.PlainText)
            scope.setObjectName("pageSubtitle")
            header_box.addWidget(scope)
            self.saved_combo.hide()
        else:
            header_box.addWidget(self.saved_combo)
        top.addLayout(header_box, 1)
        self.rates_button = self._action("Stawki\ni wskaźniki", "rates.svg"); self.rates_button.clicked.connect(self.open_rates)
        self.clear_button = self._action("Wyczyść", "clear.svg"); self.clear_button.clicked.connect(self.clear_form)
        self.xlsx_button = self._action("Raport\nExcel", "excel.svg"); self.xlsx_button.clicked.connect(lambda: self.export("xlsx"))
        self.pdf_button = self._action("Raport\nPDF", "pdf.svg"); self.pdf_button.clicked.connect(lambda: self.export("pdf"))
        for widget in (self.rates_button, self.clear_button, self.xlsx_button, self.pdf_button): top.addWidget(widget)
        root.addLayout(top)
        self.saved_combo.currentIndexChanged.connect(self.open_saved)

        upper = QHBoxLayout(); upper.setSpacing(12)
        params = self._panel("Parametry szkolenia", "parametersPanel")
        form_widget = QWidget()
        form = QGridLayout(form_widget); form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(16); form.setVerticalSpacing(8)
        for column in range(4): form.setColumnStretch(column, 1)
        self.title = QLineEdit(); self.title.setPlaceholderText("Nazwa szkolenia")
        self.start = QDateEdit(QDate.currentDate()); self.end = QDateEdit(QDate.currentDate())
        for widget in (self.start, self.end):
            widget.setDateRange(QDate(1900, 1, 1), QDate(2099, 12, 31))
            widget.setCalendarPopup(True); widget.setDisplayFormat("dd.MM.yyyy"); widget.setMinimumWidth(138)
            if self.agreement is not None:
                widget.setEnabled(False)
                widget.setToolTip("Zmień okres szkolenia w arkuszu umowy.")
        self.participants = QSpinBox(); self.participants.setRange(1, 10000); self.participants.setValue(1)
        self.benefit_count = QSpinBox(); self.benefit_count.setRange(0, 10000)
        self.benefit_count.setSuffix(" osób")
        self.rate_note = QLabel("Stawki: brak wpisów dla daty rozpoczęcia."); self.rate_note.setObjectName("mutedText")
        def caption(text, row, column):
            label = QLabel(text); label.setObjectName("mutedText")
            form.addWidget(label, row, column)
        caption("Nazwa szkolenia", 0, 0); form.addWidget(self.title, 0, 1, 1, 3)
        caption("Data rozpoczęcia", 1, 0); form.addWidget(self.start, 1, 1)
        between = QLabel("Data zakończenia"); between.setObjectName("mutedText"); form.addWidget(between, 1, 2)
        form.addWidget(self.end, 1, 3)
        caption("Liczba uczestników", 2, 0); form.addWidget(self.participants, 2, 1)
        between = QLabel("Prawo do zasiłku"); between.setObjectName("mutedText"); form.addWidget(between, 2, 2)
        form.addWidget(self.benefit_count, 2, 3)
        self.benefit_after_90_label = QLabel("W tym: po 90 dniach"); self.benefit_after_90_label.setObjectName("mutedText")
        form.addWidget(self.benefit_after_90_label, 3, 0)
        self.benefit_after_90_count = QSpinBox(); self.benefit_after_90_count.setRange(0, 10000); self.benefit_after_90_count.setSuffix(" osób")
        form.addWidget(self.benefit_after_90_count, 3, 1)
        self.benefit_after_90_label.hide(); self.benefit_after_90_count.hide()
        self.participant_note = QLabel("Uczestnicy bez prawa do zasiłku: 1 • Miesiące: 1 • Godziny: 0")
        self.participant_note.setObjectName("mutedText"); self.participant_note.setWordWrap(True)
        form.addWidget(self.participant_note, 3, 2, 1, 2)
        caption("Stawki z bazy centralnej", 4, 0); form.addWidget(self.rate_note, 4, 1, 1, 3)
        params.layout_widget.layout().addWidget(form_widget, 0, Qt.AlignmentFlag.AlignTop)
        upper.addWidget(params, 55)
        summary = self._panel("Podsumowanie planowanych kosztów", "summaryPanel")
        self.scholarship_total = self._summary_card(summary.layout_widget, "Stypendia", ACCENT)
        self.pension_total = self._summary_card(summary.layout_widget, "Składki emerytalne", RAIL)
        self.disability_total = self._summary_card(summary.layout_widget, "Składki rentowe", RAIL)
        self.accident_total = self._summary_card(summary.layout_widget, "Składki wypadkowe", RAIL)
        self.zus_total = self._summary_card(summary.layout_widget, "ZUS łącznie", RAIL)
        self.tax_total = self._summary_card(summary.layout_widget, "Podatek dochodowy", RAIL)
        self.tax_total.setText("0,00 zł • zwolnione z PIT")
        self.tax_note=QLabel("Składka zdrowotna: 0,00 zł • stypendium zwolnione z PIT"); self.tax_note.setObjectName("mutedText")
        summary.layout_widget.layout().addWidget(self.tax_note)
        self.cost_total = self._summary_card(summary.layout_widget, "Łączny koszt", ACCENT, emphasis=True)
        self.calculation_status = QLabel("Wprowadź parametry i wybierz „Oblicz”."); self.calculation_status.setWordWrap(True); self.calculation_status.setObjectName("mutedText")
        self.calculation_status_scroll = QScrollArea(); self.calculation_status_scroll.setWidgetResizable(True)
        self.calculation_status_scroll.setMinimumHeight(54); self.calculation_status_scroll.setMaximumHeight(90)
        self.calculation_status_scroll.setStyleSheet("QScrollArea{border:0;background:transparent;} QScrollArea QWidget{background:transparent;}")
        self.calculation_status_scroll.setWidget(self.calculation_status)
        summary.layout_widget.layout().addWidget(self.calculation_status_scroll)
        upper.addWidget(summary, 45)
        root.addLayout(upper)

        schedule = self._panel("Harmonogram miesięczny", "schedulePanel")
        self.schedule = QTableWidget(0, 12)
        self.schedule.setHorizontalHeaderLabels(("Miesiąc", "Okres szkolenia", "Dni", "Liczba godzin",
            "Stypendium na osobę bez zasiłku", "Stypendium na osobę z zasiłkiem", "Stypendia łącznie",
            "Emerytalna", "Rentowa", "Wypadkowa", "ZUS łącznie", "Koszt całkowity"))
        schedule_header = self.schedule.horizontalHeader()
        schedule_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        schedule_header.setStretchLastSection(False)
        schedule_header.setDefaultAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter)
        schedule_header.setMinimumSectionSize(80)
        schedule_header.setFixedHeight(42)
        self.schedule.verticalHeader().hide()
        self.schedule.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.schedule.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.schedule.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        for column, width in enumerate((150, 205, 70, 110, 220, 220, 180, 145, 145, 145, 170, 190)):
            self.schedule.setColumnWidth(column, width)
        self.schedule.setObjectName("stipendSchedule")
        self.schedule.verticalHeader().setDefaultSectionSize(36)
        self.schedule_width_key = "stipend_training_schedule_widths"
        self.load_schedule_widths()
        schedule_header.sectionResized.connect(self.save_schedule_widths)
        self.schedule.setAlternatingRowColors(True); self.schedule.setMinimumHeight(190)
        self.schedule.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        schedule.layout_widget.layout().addWidget(self.schedule)
        self.year_summary = QLabel(""); self.year_summary.setWordWrap(True); self.year_summary.setObjectName("mutedText")
        schedule.layout_widget.layout().addWidget(self.year_summary)
        root.addWidget(schedule, 1)

        footer = QHBoxLayout()
        footer.addWidget(QLabel("Planowanie list stypendiów • dane lokalne" if self.engage
                                else "Dane lokalne • planowanie nie angażuje środków"))
        footer.addStretch()
        self.calc_button = QPushButton("Oblicz"); self.calc_button.setObjectName("secondaryAction")
        self.save_button = QPushButton("Angażuj" if self.engage else "Zapisz kalkulację")
        self.save_button.setObjectName("primaryAction")
        self.calc_button.clicked.connect(self.calculate)
        self.save_button.clicked.connect(self.engage_calculation if self.engage else self.save_calculation)
        footer.addWidget(self.calc_button); footer.addWidget(self.save_button); root.addLayout(footer)
        self._valid_start = self.start.date()
        self._valid_end = self.end.date()
        self.start.dateChanged.connect(self.start_date_changed)
        self.end.dateChanged.connect(self.end_date_changed)
        self.participants.valueChanged.connect(self.participants_changed)
        self.benefit_count.valueChanged.connect(self.participants_changed)
        self.benefit_after_90_count.valueChanged.connect(self.participants_changed)
        if self.agreement is not None:
            self.load_engagement(json.loads(agreement["planner_inputs"]) if agreement.get("planner_inputs") else {})
        else:
            self.validate_counts()
            self.update_rate_note()
            self.rebuild_months()
            self.reload_saved()

    def load_engagement(self, inputs):
        widgets = (self.start, self.end, self.participants, self.benefit_count, self.benefit_after_90_count)
        blockers = [QSignalBlocker(widget) for widget in widgets]
        self.title.setText(inputs.get("title", ""))
        self.start.setDate(QDate.fromString(self.agreement["starts_on"], "yyyy-MM-dd"))
        self.end.setDate(QDate.fromString(self.agreement["ends_on"], "yyyy-MM-dd"))
        self._valid_start, self._valid_end = self.start.date(), self.end.date()
        self.participants.setValue(inputs.get("participants", 1))
        self.benefit_count.setMaximum(self.participants.value())
        self.benefit_count.setValue(inputs.get("benefit_count", 0))
        self.benefit_after_90_count.setMaximum(self.benefit_count.value())
        self.benefit_after_90_count.setValue(inputs.get("benefit_after_90_count", 0))
        for blocker in blockers:
            blocker.unblock()
        self.validate_counts()
        self.rate_snapshot_by_key = {}
        self.rebuild_months(inputs.get("hours", {}))
        self.update_rate_note()
        self.calculate(show_messages=False)

    def validate_counts(self):
        self.benefit_count.setMaximum(self.participants.value())
        self.benefit_after_90_count.setMaximum(self.benefit_count.value())
        show_after_90 = self.benefit_count.value() > 0
        self.benefit_after_90_label.setVisible(show_after_90)
        self.benefit_after_90_count.setVisible(show_after_90)

    def participants_changed(self, *_):
        self.validate_counts()
        self.update_rate_note()
        if not self._suspend_recalc:
            self.rate_snapshot_by_key = {}
            self.calculate(show_messages=False)

    def update_rate_note(self):
        months = getattr(self, "month_data", [])
        days = [item["key"] + "-01" for item in months] or [self.start.date().toString("yyyy-MM-dd")]
        relevant = ["benefit_grosze", "training_percent", "training_min_percent", "training_min_hours",
                    "pension_percent", "disability_percent", "accident_percent"]
        if self.benefit_after_90_count.value() > 0:
            relevant.append("benefit_after_90_grosze")
        groups = {}
        any_estimated = False
        for day in days:
            rates = self.store.rates_for(day, planning_fallback=True)
            signature = tuple((key, rates.get(key, {}).get("value"), rates.get(key, {}).get("estimated", False)) for key in relevant)
            groups.setdefault(signature, []).append(day)
        summaries = []
        for signature, periods in groups.items():
            rates = dict(zip(relevant, (self.store.rates_for(periods[0], planning_fallback=True).get(key) for key in relevant)))
            period_label = ", ".join(date.fromisoformat(day).strftime("%m.%Y") for day in periods)
            values = []
            for key in relevant:
                item = rates.get(key)
                if not item: continue
                raw = item["value"]
                if RATE_UNITS.get(key) == "zł":
                    value = f"{format_amount(int(Decimal(raw)))} zł"
                else:
                    value = f"{raw} {RATE_UNITS.get(key, '')}".strip().replace(".", ",")
                caption = RATE_LABELS[key].rsplit(" (", 1)[0]
                values.append(f"{caption}: {value}")
                any_estimated = any_estimated or bool(item.get("estimated"))
            if values:
                summaries.append(f"{period_label}: " + " • ".join(values))
        text = "\n".join(summaries) if summaries else "Brak zatwierdzonych stawek dla okresu szkolenia."
        if any_estimated:
            text += "\nSzacunek: poza okresem obowiązywania użyto ostatnich zatwierdzonych wartości z bazy centralnej."
        self.rate_note.setText(text)
        self.rate_note.setWordWrap(True)

    def start_date_changed(self, value):
        self.change_training_date("start", value)

    def end_date_changed(self, value):
        self.change_training_date("end", value)

    def change_training_date(self, which, value):
        start_q = value if which == "start" else self.start.date()
        end_q = value if which == "end" else self.end.date()
        if end_q < start_q:
            QMessageBox.warning(self, "Nieprawidłowy okres", "Data zakończenia szkolenia nie może być wcześniejsza niż data rozpoczęcia.")
            control, previous = (self.start, self._valid_start) if which == "start" else (self.end, self._valid_end)
            control.blockSignals(True); control.setDate(previous); control.blockSignals(False)
            self.calculation_status.setText("Nieprawidłowy okres: data zakończenia nie może poprzedzać rozpoczęcia. Zachowano poprzednie daty.")
            return
        old_hours = {item["key"]: item["hours"] for item in self.month_data}
        new_keys = {item["key"] for item in months_between(qdate_to_date(start_q), qdate_to_date(end_q))}
        removed_with_hours = [item["label"] for item in self.month_data
                              if item["key"] not in new_keys and item["hours"] is not None]
        if removed_with_hours:
            detail = ", ".join(removed_with_hours)
            answer = QMessageBox.question(self, "Zmiana okresu szkolenia",
                f"Zmiana okresu usunie wprowadzone godziny dla: {detail}. Kontynuować?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                control, previous = (self.start, self._valid_start) if which == "start" else (self.end, self._valid_end)
                control.blockSignals(True); control.setDate(previous); control.blockSignals(False)
                return
        self._valid_start, self._valid_end = start_q, end_q
        self.rate_snapshot_by_key = {}
        self.rebuild_months(old_hours)
        self.update_rate_note()

    def rebuild_months(self, previous_hours=None):
        start, end = qdate_to_date(self.start.date()), qdate_to_date(self.end.date())
        if end < start:
            self.month_data = []
            self.schedule.setRowCount(0)
            self.year_summary.setText("Data zakończenia nie może poprzedzać daty rozpoczęcia.")
            self.reset_summary()
            return
        old_hours = previous_hours if previous_hours is not None else {item["key"]: item["hours"] for item in self.month_data}
        self.month_data = []
        try:
            for item in months_between(start, end):
                item["hours"] = old_hours.get(item["key"])
                self.month_data.append(item)
        except ValueError:
            self.month_data = []
        self.schedule.clearContents()
        self.schedule.setRowCount(len(self.month_data) + 1)
        for row, item in enumerate(self.month_data):
            month_item = QTableWidgetItem(item["label"].capitalize())
            month_item.setTextAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
            self.schedule.setItem(row, 0, month_item)
            period = QTableWidgetItem(f"{display_date(date.fromisoformat(item['period_start']))} – {display_date(date.fromisoformat(item['period_end']))}")
            period.setFlags(period.flags() & ~Qt.ItemFlag.ItemIsEditable); self.schedule.setItem(row, 1, period)
            days = QTableWidgetItem(str(item["days"])); days.setFlags(days.flags() & ~Qt.ItemFlag.ItemIsEditable)
            days.setTextAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter); self.schedule.setItem(row, 2, days)
            hours = QSpinBox(); hours.setRange(-1, 744); hours.setSpecialValueText(" "); hours.setFixedHeight(30)
            hours.setValue(-1 if item["hours"] is None else item["hours"])
            hours.valueChanged.connect(lambda value, r=row: self.set_month_hours(r, value))
            self.schedule.setCellWidget(row, 3, hours)
            self.schedule.setRowHeight(row, 40)
            for col in range(4, 12):
                cell = QTableWidgetItem("—")
                cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.schedule.setItem(row, col, cell)
        total_row = len(self.month_data)
        for col in range(12):
            cell = QTableWidgetItem("RAZEM" if col == 0 else "" if col in (1, 2, 3) else "—")
            cell.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
            cell.setBackground(QColor("#173456"))
            cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
            cell.setTextAlignment((Qt.AlignmentFlag.AlignCenter if col == 2 else
                                   Qt.AlignmentFlag.AlignRight if col >= 4 else Qt.AlignmentFlag.AlignLeft)
                                  | Qt.AlignmentFlag.AlignVCenter)
            self.schedule.setItem(total_row, col, cell)
        self.schedule.setRowHeight(total_row, 38)
        self.update_hour_total()
        self.year_summary.setText("")
        if not self._suspend_recalc:
            self.calculate(show_messages=False)

    def update_hour_total(self):
        total = self.total_training_hours()
        total_item = self.schedule.item(len(self.month_data), 3)
        if total_item:
            total_item.setText(f"{total} h" if any(item["hours"] is not None for item in self.month_data) else "")
        if hasattr(self, "participant_note"):
            self.participant_note.setText(
                f"Bez prawa do zasiłku: {max(0,self.participants.value()-self.benefit_count.value())} • "
                f"Miesiące: {len(self.month_data)} • Godziny: {total}")

    def set_month_hours(self, row, hours):
        if 0 <= row < len(self.month_data):
            self.month_data[row]["hours"] = None if hours < 0 else hours
            self.update_hour_total()
            self.rate_snapshot_by_key = {}
            if not self._suspend_recalc:
                self.calculate(show_messages=False)

    def load_schedule_widths(self):
        settings = profile_settings()
        widths = settings.value(self.schedule_width_key, [])
        if isinstance(widths, str):
            try: widths = json.loads(widths)
            except ValueError: widths = []
        if isinstance(widths, list):
            header = self.schedule.horizontalHeader(); header.blockSignals(True)
            minimums = (120, 170, 60, 90, 170, 170, 155, 110, 110, 110, 135, 160)
            for column, width in enumerate(widths[:12]):
                try: header.resizeSection(column, max(minimums[column], min(int(width), 1200)))
                except (TypeError, ValueError): pass
            header.blockSignals(False)

    def save_schedule_widths(self, *_):
        header = self.schedule.horizontalHeader()
        profile_settings().setValue(
            self.schedule_width_key, [header.sectionSize(i) for i in range(12)])

    def reset_summary(self):
        self.last_calculation = None
        self.scholarship_total.setText("—"); self.pension_total.setText("—")
        self.disability_total.setText("—"); self.accident_total.setText("—")
        self.zus_total.setText("do wyliczenia"); self.tax_total.setText("0,00 zł • zwolnione z PIT")
        self.cost_total.setText("do wyliczenia")
        for row in range(len(self.month_data)):
            for col in range(4, 12):
                item = self.schedule.item(row, col)
                if item: item.setText("—")
        self.calculation_status.setText("Zmień parametry lub kliknij „Oblicz”, aby przeliczyć dostępne miesiące.")

    def _rate_problem(self, key, day):
        expected = RATE_UNITS.get(key)
        candidates = [rate for rate in self.store.rates() if rate["key"] == key
                     and rate.get("status", "Zatwierdzona") == "Zatwierdzona"
                     and rate["valid_from"] <= day
                     and (not rate["valid_to"] or rate["valid_to"] >= day)]
        label = RATE_LABELS.get(key, key)
        if candidates:
            rate = max(candidates, key=lambda value: value["valid_from"])
            if rate.get("requires_review"):
                return f"Wskaźnik „{label}” wymaga weryfikacji."
            if expected and rate.get("unit") != expected:
                return f"Nieprawidłowa jednostka wskaźnika „{label}”: oczekiwano {expected}."
        value_date = date.fromisoformat(day)
        month = f"{POLISH_MONTHS[value_date.month]} {value_date.year}"
        return f"Brak zatwierdzonej stawki „{label}” dla {month}."

    @staticmethod
    def _format_money(value):
        return f"{format_amount(value)} zł" if value is not None else "—"

    def _month_rates(self, month):
        """Jedynym źródłem stawek jest centralna baza; przyszłe okresy są oznaczane jako szacunek."""
        day = month["period_start"]
        rates = self.store.rates_for(day, planning_fallback=True)
        accident = rates.get("accident_percent")
        if accident and (accident.get("estimated") or
                         accident["valid_to"] and accident["valid_to"] < month["period_end"]):
            rates.pop("accident_percent")
        return rates

    def total_training_hours(self):
        return sum(item.get("hours") or 0 for item in self.month_data)

    @staticmethod
    def _monthly_stipend(month, rates, participants, eligible_count, after_90_count=0):
        """Calculate each participant category separately, then sum integer grosze."""
        benefit = int(Decimal(rates["benefit_grosze"]["value"]))
        percent = Decimal(rates["training_percent"]["value"])
        minimum = Decimal(rates["training_min_percent"]["value"])
        threshold = int(Decimal(rates["training_min_hours"]["value"]))
        hours = month["hours"]
        days = None if month["full_month"] else month["days"]
        regular = stipend_for_person(benefit, hours, percent=percent, minimum_percent=minimum,
                                    days_in_period=days, threshold_hours=threshold)
        eligible = stipend_for_person(benefit, hours, percent=percent, minimum_percent=minimum,
                                     eligible=True, days_in_period=days, threshold_hours=threshold)
        after90_missing=bool(after_90_count and "benefit_after_90_grosze" not in rates)
        after90_benefit = int(Decimal(rates["benefit_after_90_grosze"]["value"])) if after_90_count and not after90_missing else benefit
        eligible_after90 = (stipend_for_person(benefit, hours, percent=percent, minimum_percent=minimum,
            eligible=True, days_in_period=days, threshold_hours=threshold,
            benefit_floor_grosze=after90_benefit) if not after90_missing else None)
        regular_count = participants - eligible_count
        normal_eligible_count = eligible_count - after_90_count
        total = (regular * regular_count + eligible * normal_eligible_count + eligible_after90 * after_90_count) if not after90_missing else None
        groups = [(regular, regular_count), (eligible, normal_eligible_count)]
        if after_90_count and not after90_missing: groups.append((eligible_after90, after_90_count))
        return regular, eligible, eligible_after90, total, groups

    @staticmethod
    def _monthly_zus(rates, month_label, groups, *, groups_complete=True):
        """Calculate each available contribution independently, by participant."""
        keys = (("pension_percent", "pension_grosze", "emerytalnej"),
                ("disability_percent", "disability_grosze", "rentowej"),
                ("accident_percent", "accident_grosze", "wypadkowej"))
        amounts = {amount: None for _, amount, _ in keys}
        columns, issues = {}, []
        for rate_key, amount_key, polish in keys:
            if rate_key not in rates:
                columns[rate_key] = "brak stawki"
                issues.append(f"Brak zatwierdzonej stawki składki {polish} dla {month_label}.")
                continue
            if groups is None:
                columns[rate_key] = "—"
                continue
            total = 0
            for stipend_grosze, count in groups:
                if count:
                    total += contribution_for_person(stipend_grosze, rates[rate_key]["value"]) * count
            amounts[amount_key] = total
            columns[rate_key] = format_amount(total) + (" zł" if groups_complete else " zł (częściowo)")
        amounts["zus_grosze"] = sum(amounts[key] for _, key, _ in keys) if groups_complete and all(amounts[key] is not None for _, key, _ in keys) else None
        columns["zus_total"] = format_amount(amounts["zus_grosze"]) + " zł" if amounts["zus_grosze"] is not None else "niepełny"
        return amounts, columns, issues

    def calculate(self, show_messages=True):
        """Przelicza każdy miesiąc niezależnie; niezatwierdzone formuły ZUS pozostają puste."""
        if self._suspend_recalc:
            return
        count = self.participants.value()
        eligible_count = min(self.benefit_count.value(), count)
        month_rows, snapshots, issues, annual = [], [], [], {}
        total_stipend = 0
        calculated_months = 0
        rates_by_month = []
        required = ("benefit_grosze", "training_percent", "training_min_percent", "training_min_hours")
        after_90_count = min(self.benefit_after_90_count.value(), eligible_count)
        for row, item in enumerate(self.month_data):
            day = item["key"] + "-01"
            rates = self._month_rates(item)
            rates_by_month.append(rates)
            snapshots.append({key: value.copy() for key, value in rates.items()})
            row_issues = []
            for key in required:
                if key not in rates:
                    row_issues.append(self._rate_problem(key, day))
            after90_missing=after_90_count and "benefit_after_90_grosze" not in rates
            if after90_missing:
                row_issues.append(self._rate_problem("benefit_after_90_grosze", day)+" Kalkulacja innych grup pozostaje dostępna.")
            if item["hours"] is None:
                row_issues.append(f"{item['label'].capitalize()}: wpisz liczbę godzin szkolenia.")
            regular = eligible = eligible_after90 = line_total = None
            groups = None
            core_block=any(key not in rates for key in required) or item["hours"] is None
            if not core_block:
                try:
                    regular, eligible, eligible_after90, line_total, groups = self._monthly_stipend(
                        item, rates, count, eligible_count, after_90_count)
                    if line_total is not None:
                        calculated_months += 1
                        total_stipend += line_total
                        annual.setdefault(item["year"], {"stipend": 0, "pension": 0, "disability": 0, "accident": 0, "cost": 0})
                        annual[item["year"]]["stipend"] += line_total
                    if line_total is not None and not item["full_month"]:
                        row_issues.append(f"{item['label'].capitalize()}: {item['days']} dni okresu. "
                                          "Proporcja z dzielnikiem 30 (art. 237 ust. 1 pkt 2 i ust. 3).")
                except (ValueError, ArithmeticError, KeyError) as error:
                    row_issues.append(f"{item['label'].capitalize()}: błąd danych wejściowych ({error}).")
            issues.extend(row_issues)
            self.schedule.item(row, 4).setText(self._format_money(regular))
            eligible_text = "—" if eligible is None else self._format_money(eligible)
            if after_90_count and after_90_count != eligible_count:
                eligible_text = "różne grupy"
            elif after_90_count:
                eligible_text = self._format_money(eligible_after90)
            self.schedule.item(row, 5).setText(eligible_text)
            self.schedule.item(row, 6).setText(self._format_money(line_total))
            zus_amounts, zus_columns, zus_issues = self._monthly_zus(rates, item["label"], groups, groups_complete=not after90_missing)
            issues.extend(zus_issues)
            row_issues.extend(zus_issues)
            if line_total is not None:
                annual.setdefault(item["year"], {"stipend": 0, "pension": 0, "disability": 0, "accident": 0, "cost": 0})
                for annual_key, amount_key in (("pension","pension_grosze"),("disability","disability_grosze"),("accident","accident_grosze")):
                    if zus_amounts.get(amount_key) is not None: annual[item["year"]][annual_key] += zus_amounts[amount_key]
            for col, key in zip((7, 8, 9), ("pension_percent", "disability_percent", "accident_percent")):
                self.schedule.item(row, col).setText(zus_columns[key])
            self.schedule.item(row, 10).setText(zus_columns["zus_total"])
            cost = (line_total + zus_amounts["zus_grosze"]) if line_total is not None and zus_amounts["zus_grosze"] is not None else None
            if cost is not None: annual[item["year"]]["cost"] += cost
            self.schedule.item(row, 11).setText(self._format_money(cost))
            background = QBrush(QColor("#4a3b2b")) if any(rate.get("estimated") for rate in rates.values()) else QBrush()
            for col in range(12):
                cell = self.schedule.item(row, col)
                if cell:
                    cell.setBackground(background)
            month_rows.append({"key": item["key"], "year": item["year"], "hours": item["hours"],
                               "days": item["days"], "period_start": item["period_start"], "period_end": item["period_end"],
                               "regular_grosze": regular, "eligible_grosze": eligible,
                               "eligible_after_90_grosze": eligible_after90,
                               "total_grosze": line_total, "issues": row_issues,
                               **zus_amounts, "cost_grosze": cost})

        total_row = len(self.month_data)
        hours_sum = self.total_training_hours()
        self.schedule.item(total_row, 3).setText(f"{hours_sum} h" if any(item["hours"] is not None for item in self.month_data) else "")
        self.schedule.item(total_row, 6).setText(self._format_money(total_stipend) if calculated_months else "—")
        contribution_totals = {}
        for key in ("pension_grosze", "disability_grosze", "accident_grosze", "zus_grosze", "cost_grosze"):
            vals = [row.get(key) for row in month_rows]
            contribution_totals[key] = sum(v for v in vals if v is not None) if vals and all(v is not None for v in vals) else None
        for col, key in zip((7,8,9,10,11), ("pension_grosze","disability_grosze","accident_grosze","zus_grosze","cost_grosze")):
            self.schedule.item(total_row,col).setText(self._format_money(contribution_totals[key]))
        stipend_text=self._format_money(total_stipend) if calculated_months else "—"
        if calculated_months < len(self.month_data) and calculated_months:
            stipend_text += " (częściowo)"
        self.scholarship_total.setText(stipend_text)
        self.pension_total.setText(self._format_money(contribution_totals["pension_grosze"]))
        self.disability_total.setText(self._format_money(contribution_totals["disability_grosze"]))
        self.accident_total.setText(self._format_money(contribution_totals["accident_grosze"]))
        self.zus_total.setText(self._format_money(contribution_totals["zus_grosze"]))
        self.cost_total.setText(self._format_money(contribution_totals["cost_grosze"]) if contribution_totals["cost_grosze"] is not None else "niepełny")
        estimated = any(rate.get("estimated") for rates in rates_by_month for rate in rates.values())
        stipend_keys = required + (("benefit_after_90_grosze",) if after_90_count else ())
        estimate_details = self.estimated_stipend_details(
            ((item["label"], rates) for item, rates in zip(self.month_data, rates_by_month)), stipend_keys)
        if estimate_details:
            issues.append("Kwoty stypendiów są szacunkowe w miesiącach bez zatwierdzonych stawek.")
            issues.extend(estimate_details)
        if any(rates.get(key, {}).get("estimated") for rates in rates_by_month
               for key in ("pension_percent", "disability_percent", "accident_percent")):
            issues.append("Część składek ZUS obliczono na podstawie wcześniejszych stawek.")
        if not calculated_months: issues.insert(0, "Nie obliczono stypendium: sprawdź komunikaty dotyczące miesięcy.")
        self.calculation_status.setText("\n".join(dict.fromkeys(issues)))
        years=sorted({m["year"] for m in self.month_data})
        if len(years) > 1:
            year_labels=[]
            for year in years:
                year_rows=[r for r in month_rows if r["year"]==year]
                def complete_sum(key):
                    values=[r.get(key) for r in year_rows]
                    return sum(values) if values and all(value is not None for value in values) else None
                stipend_value=complete_sum("total_grosze"); zus_value=complete_sum("zus_grosze"); cost_value=complete_sum("cost_grosze")
                fmt=lambda value: format_amount(value)+" zł" if value is not None else "niepełny"
                year_labels.append(f"{year}: stypendia {fmt(stipend_value)}, ZUS {fmt(zus_value)}, koszt {fmt(cost_value)}")
            self.year_summary.setText("Podział na lata budżetowe: " + " • ".join(year_labels))
        else:
            self.year_summary.setText("")
        annual_totals={}
        for year in sorted({m["year"] for m in self.month_data}):
            year_rows=[r for r in month_rows if r["year"]==year]
            def year_sum(key):
                values=[r.get(key) for r in year_rows]
                return sum(values) if values and all(value is not None for value in values) else None
            annual_totals[year]={"stipend":year_sum("total_grosze"),
                "zus":year_sum("zus_grosze"),"cost":year_sum("cost_grosze")}
        self.last_calculation = {"title": self.title.text().strip(), "start": self.start.date().toString("yyyy-MM-dd"),
            "end": self.end.date().toString("yyyy-MM-dd"), "participants": count,
            "benefit_count": eligible_count, "benefit_after_90_count": after_90_count,
            "participants_without_benefit": count-eligible_count,
            "total_hours": hours_sum, "months": [item.copy() for item in self.month_data], "rates": snapshots,
            "month_rows": month_rows, "stipends_grosze": total_stipend if calculated_months else None,
            "calculated_months": calculated_months, "estimated_rates": estimated,
            "stipend_estimate_details": estimate_details,
            "annual_totals": annual_totals, "engine_version": "0.3.5",
            "incomplete": any(row.get("total_grosze") is None or row.get("cost_grosze") is None for row in month_rows), "issues": list(dict.fromkeys(issues)),
            "calculation_status": self.calculation_status.text(),
            "legal_basis": ["Ustawa z 20 marca 2025 r. o rynku pracy i służbach zatrudnienia: art. 234 ust. 2, 3 i 8, art. 254"]}

    def clear_form(self):
        if self.agreement is not None:
            self.load_engagement({})
            return
        self._suspend_recalc = True
        self.calculation_id = None; self.rate_snapshot_by_key = {}; self.title.clear(); self.participants.setValue(1); self.benefit_count.setValue(0); self.benefit_after_90_count.setValue(0)
        current = QDate.currentDate()
        self.start.blockSignals(True); self.end.blockSignals(True)
        self.start.setDate(current); self.end.setDate(current)
        self.start.blockSignals(False); self.end.blockSignals(False)
        self._valid_start, self._valid_end = current, current
        self.rebuild_months(); self.last_calculation = None; self._suspend_recalc = False
        self.update_rate_note()
        self.calculate(show_messages=False)
        self.saved_combo.setCurrentIndex(-1)

    def reload_saved(self):
        selected_id = self.calculation_id
        self.saved_combo.blockSignals(True); self.saved_combo.clear(); self.saved_combo.addItem("Nowa kalkulacja", None)
        for row in self.store.calculations(): self.saved_combo.addItem(f"{row['title']} • v{row.get('version_no',1)} • {row['start_date']}", row["id"])
        selected_index = self.saved_combo.findData(selected_id) if selected_id else 0
        self.saved_combo.setCurrentIndex(max(0, selected_index)); self.saved_combo.blockSignals(False)

    def open_saved(self, index):
        calculation_id = self.saved_combo.itemData(index)
        if not calculation_id:
            self.calculation_id = None; self.rate_snapshot_by_key = {}; self.last_calculation = None; return
        data = self.store.calculation(calculation_id)
        if not data: return
        self._suspend_recalc = True
        self.calculation_id = calculation_id; self.title.setText(data["title"])
        saved_start, saved_end = QDate.fromString(data["start"], "yyyy-MM-dd"), QDate.fromString(data["end"], "yyyy-MM-dd")
        self.start.blockSignals(True); self.end.blockSignals(True)
        self.start.setDate(saved_start); self.end.setDate(saved_end)
        self.start.blockSignals(False); self.end.blockSignals(False)
        self._valid_start, self._valid_end = saved_start, saved_end
        self.participants.setValue(data["participants"]); self.benefit_count.setValue(data["benefit_count"])
        self.benefit_after_90_count.setValue(data.get("benefit_after_90_count",0))
        self.validate_counts()
        self.month_data = data.get("months", [])
        self.rebuild_months()
        self.update_rate_note()
        self.rate_snapshot_by_key = {month["key"]: snapshot for month, snapshot in
                                     zip(self.month_data, data.get("rates_snapshot") or [])}
        self.last_calculation = {"title": data["title"], "start": data["start"], "end": data["end"],
            "participants": data["participants"], "benefit_count": data["benefit_count"],
            "months": self.month_data, "rates": data.get("rates_snapshot"),
            "month_rows": data.get("month_rows"), "stipends_grosze": data.get("stipends_grosze"),
            "calculation_status": data.get("status", "Wymaga ustalenia zasad obliczeniowych.")}
        self.render_saved_calculation()
        self._suspend_recalc = False

    def render_saved_calculation(self):
        snapshot = self.last_calculation
        rows = snapshot.get("month_rows") if snapshot else None
        if not rows:
            self.reset_summary(); return
        total, annual = 0, {}
        calculated = 0
        for r, saved in enumerate(rows):
            value = saved.get("total_grosze")
            regular = saved.get("regular_grosze")
            if value is not None:
                total += value; calculated += 1
                annual.setdefault(saved["year"], {"stipend":0,"zus":None,"cost":None})
                annual[saved["year"]]["stipend"] += value
            self.schedule.item(r, 4).setText(self._format_money(regular))
            self.schedule.item(r, 5).setText(self._format_money(saved.get("eligible_grosze")))
            self.schedule.item(r, 6).setText(self._format_money(value))
            for col,key in zip((7,8,9,10,11),("pension_grosze","disability_grosze","accident_grosze","zus_grosze","cost_grosze")):
                self.schedule.item(r,col).setText(self._format_money(saved.get(key)))
        total_row = len(rows)
        stipend_complete = bool(rows) and calculated == len(rows)
        self.schedule.item(total_row, 6).setText(self._format_money(total) if stipend_complete else "—")
        self.scholarship_total.setText(self._format_money(total) if stipend_complete else (self._format_money(total)+" (częściowo)" if calculated else "—"))
        for col,key,label in ((7,"pension_grosze",self.pension_total),(8,"disability_grosze",self.disability_total),(9,"accident_grosze",self.accident_total),(10,"zus_grosze",self.zus_total),(11,"cost_grosze",self.cost_total)):
            values=[saved.get(key) for saved in rows]
            total_value=sum(v for v in values if v is not None) if values and all(v is not None for v in values) else None
            self.schedule.item(total_row,col).setText(self._format_money(total_value))
            label.setText(self._format_money(total_value) if total_value is not None else ("niepełny" if col>=10 else "—"))
        self.calculation_status.setText(snapshot.get("calculation_status", "Wymaga ustalenia zasad obliczeniowych."))
        if len(annual)>1:
            self.year_summary.setText("Podział na lata budżetowe: " + " • ".join(f"{year}: stypendia {format_amount(data['stipend'])} zł" for year,data in sorted(annual.items())))
        else:self.year_summary.setText("")

    def save_calculation(self):
        if not self.title.text().strip():
            QMessageBox.warning(self, "Brak nazwy", "Podaj nazwę szkolenia."); return
        start, end = self.start.date().toString("yyyy-MM-dd"), self.end.date().toString("yyyy-MM-dd")
        payload = {"title": self.title.text().strip(), "start": start, "end": end,
                   "participants": self.participants.value(), "benefit_count": self.benefit_count.value(),
                   "benefit_after_90_count": self.benefit_after_90_count.value(),
                   "months": self.month_data, "rates_snapshot": self.last_calculation.get("rates") if self.last_calculation else None,
                   "month_rows": self.last_calculation.get("month_rows") if self.last_calculation else None,
                   "stipends_grosze": self.last_calculation.get("stipends_grosze") if self.last_calculation else None,
                   "total_hours": self.total_training_hours(),
                   "annual_totals": self.last_calculation.get("annual_totals") if self.last_calculation else {},
                   "engine_version": "0.3.5", "assumptions": self.last_calculation.get("issues",[]) if self.last_calculation else [],
                   "status": self.calculation_status.text()}
        try:
            previous_id=self.calculation_id
            if previous_id and QMessageBox.question(self,"Zapisz nową wersję kalkulacji",
                "Zapisany wynik pozostanie niezmieniony. Zapisać obecną kalkulację jako nową wersję?",
                QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes)!=QMessageBox.StandardButton.Yes:
                return
            self.calculation_id = self.store.save_calculation(self.calculation_id, self.title.text().strip(), start, end, payload)
            self.reload_saved()
            idx = self.saved_combo.findData(self.calculation_id); self.saved_combo.setCurrentIndex(idx)
            QMessageBox.information(self, "Zapisano", "Kalkulacja została zapisana lokalnie. Nie zmieniono zaangażowania środków.")
        except (OSError, sqlite3.Error, ValueError) as error:
            QMessageBox.warning(self, "Nie zapisano kalkulacji", str(error))

    def engage_calculation(self):
        self.calculate(show_messages=False)
        result = self.last_calculation
        amounts = {row["key"]: row["total_grosze"] for row in result["month_rows"]}
        if not amounts or any(amount is None for amount in amounts.values()):
            QMessageBox.warning(self, "Niepełna kalkulacja",
                                "Uzupełnij godziny i dane potrzebne do wyliczenia stypendiów we wszystkich miesiącach.")
            return
        if not self.confirm_estimated_stipends(result["stipend_estimate_details"]):
            return
        inputs = {key: result[key] for key in ("title", "start", "end", "participants", "benefit_count",
                                               "benefit_after_90_count")}
        inputs["hours"] = {item["key"]: item["hours"] for item in self.month_data}
        try:
            saved = self.engage(inputs, amounts)
        except (ValueError, OSError, sqlite3.Error, OverflowError) as error:
            QMessageBox.warning(self, "Nie zapisano list", str(error))
            return
        if saved is not False:
            self.go_back()

    def open_rates(self):
        self.show_rate_register()
        self.rate_snapshot_by_key = {}
        self.update_rate_note()
        if self.agreement is None:
            self.reload_saved()
        self.calculate(show_messages=False)

    def report(self):
        computed = {row["key"]: row for row in (self.last_calculation or {}).get("month_rows", [])}
        rows = []
        for item in self.month_data:
            saved = computed.get(item["key"])
            rows.append((item["label"].capitalize(),
                f"{display_date(date.fromisoformat(item['period_start']))} – {display_date(date.fromisoformat(item['period_end']))}",
                item["days"], item["hours"], saved.get("regular_grosze") if saved else None,
                ("różne grupy" if 0<self.benefit_after_90_count.value()<self.benefit_count.value() else
                 saved.get("eligible_after_90_grosze") if saved and self.benefit_after_90_count.value()==self.benefit_count.value() and self.benefit_count.value() else
                 saved.get("eligible_grosze") if saved else None),
                saved.get("total_grosze") if saved else None,
                saved.get("pension_grosze") if saved else None, saved.get("disability_grosze") if saved else None,
                saved.get("accident_grosze") if saved else None, saved.get("zus_grosze") if saved else None,
                saved.get("cost_grosze") if saved else None))
        complete_rows = [computed.get(item["key"]) for item in self.month_data]
        total_stipend = sum(x["total_grosze"] for x in complete_rows) if complete_rows and all(x and x.get("total_grosze") is not None for x in complete_rows) else None
        def all_sum(key):
            vals=[x.get(key) if x else None for x in complete_rows]
            return sum(vals) if vals and all(v is not None for v in vals) else None
        total = ("RAZEM", "", sum(item["days"] for item in self.month_data),
                 sum(item["hours"] for item in self.month_data if item["hours"] is not None), None, None,
                 total_stipend, all_sum("pension_grosze"), all_sum("disability_grosze"),
                 all_sum("accident_grosze"), all_sum("zus_grosze"), all_sum("cost_grosze"))
        annual = (self.last_calculation or {}).get("annual_totals", {})
        year_breakdown = "; ".join(f"{year}: stypendia {format_amount(v['stipend'])+' zł' if v.get('stipend') is not None else 'niepełne'}, ZUS {format_amount(v['zus'])+' zł' if v.get('zus') is not None else 'niepełny'}, koszt {format_amount(v['cost'])+' zł' if v.get('cost') is not None else 'niepełny'}" for year,v in sorted(annual.items())) or "—"
        metadata = (("Nazwa szkolenia", self.title.text().strip()),
                    ("Data rozpoczęcia", display_date(qdate_to_date(self.start.date()))),
                    ("Data zakończenia", display_date(qdate_to_date(self.end.date()))),
                    ("Liczba uczestników", str(self.participants.value())),
                    ("Uczestnicy z prawem do zasiłku", str(self.benefit_count.value())),
                    ("W tym po pierwszych 90 dniach", str(self.benefit_after_90_count.value())),
                    ("Uczestnicy bez prawa do zasiłku", str(max(0,self.participants.value()-self.benefit_count.value()))),
                    ("Łączna liczba godzin", str(self.total_training_hours())),
                    ("Podsumowanie", self.calculation_status.text()),
                    ("Stawki i okresy", self.rate_metadata()),
                    ("Koszty według lat budżetowych", year_breakdown),
                    ("Podatek dochodowy", "0,00 zł — stypendium zwolnione z PIT"),
                    ("Składka zdrowotna", "0,00 zł — art. 83 ust. 2 w standardowym przypadku"),
                    ("Wersja silnika", "0.3.5"),
                    ("Podstawa prawna", "Dz.U. 2026 poz. 1575, art. 224 ust. 1 pkt 1, art. 234, art. 237, art. 254; ustawa o systemie ubezpieczeń społecznych"))
        cols = (ReportColumn("Miesiąc", 18), ReportColumn("Okres szkolenia", 26), ReportColumn("Dni", 8),
                ReportColumn("Liczba godzin", 14), ReportColumn("Stypendium na osobę bez zasiłku", 22, True),
                ReportColumn("Stypendium na osobę z zasiłkiem", 22, True), ReportColumn("Stypendia łącznie", 20, True),
                ReportColumn("Emerytalna", 17, True), ReportColumn("Rentowa", 15, True),
                ReportColumn("Wypadkowa", 17, True), ReportColumn("ZUS łącznie", 18, True),
                ReportColumn("Koszt całkowity", 19, True))
        if self.agreement is not None:
            metadata = (("Nr umowy", self.agreement["contract"]), ("Uczestnik", self.agreement["participant"])) + metadata
        return TableReport("Planowanie stypendium szkoleniowego", metadata, cols, tuple(rows), total)

    def rate_metadata(self):
        if not self.last_calculation or not self.last_calculation.get("rates"):
            return "Brak zastosowanych stawek; wymaga konfiguracji."
        items = []
        for month, snapshot in zip(self.month_data, self.last_calculation["rates"]):
            parts = [f"{RATE_LABELS.get(key,key)}: {value['value']} (od {value['valid_from']} do {value['valid_to'] or 'bez końca'})"
                     for key, value in snapshot.items()]
            items.append(f"{month['label']}: " + "; ".join(parts))
        return " | ".join(items)

    def export(self, extension):
        try:
            safe = "".join(c if c.isalnum() or c in " -_" else "-" for c in (self.title.text().strip() or "kalkulacja"))
            export_report_file(self, self.report(), extension, f"Planowanie stypendium {safe}")
        except (OSError, ValueError, ImportError) as error:
            QMessageBox.warning(self, "Błąd raportu", str(error))
