"""Lokalny zapis danych modułu Angażowanie środków."""

from contextlib import contextmanager
from datetime import date, datetime
import json
import sqlite3

from .refund_schedule import (REFUND_MONTHS_MAX, paid_refund_amount, parse_refund_period, planned_refund_tranches,
                              refund_end, refund_month_in_period, split_refund_tranches)
from .stipend_schedule import (EARLIEST_STIPEND_DATE, INTERNSHIP_LAYOUT, LATEST_STIPEND_DATE, STIPEND_LAYOUTS,
                               TRAINING_LAYOUT, active_stipend_lists, stipend_months)

DEFAULT_TASKS = (
    "Szkolenia – faktury",
    "Szkolenia – stypendium",
    "Bon na kształcenie – faktury",
    "Bon na kształcenie – stypendium",
    "Staże – stypendium",
    "Środki na działalność gospodarczą",
)
MONITOR_LAYOUTS = {
    "invoices": "Faktury", INTERNSHIP_LAYOUT: "Stypendia stażowe", TRAINING_LAYOUT: "Stypendia szkoleniowe",
    "refunds": "Refundacje wynagrodzenia",
    "grants": "Dotacje", "none": "Bez przypisanego układu",
}
REFUND_FIELDS = ("contract", "amount_grosze", "beneficiary", "term", "participant")
REFUND_PERIOD_FIELDS = ("starts_on", "ends_on")
REFUND_PLAN_FIELDS = ("monthly_rate_grosze", "refund_months", "starts_on")
TRANCHE_FLAGS = ("submitted", "corrected", "paid")
REFUND_STATUS_DATES = {"submitted": "submitted_on", "corrected": "correction_on"}
TRANCHE_FIELDS = ("refund_month", "amount_grosze", "planned_payment_date", "submitted_on", "correction_on", *TRANCHE_FLAGS)
STIPEND_FIELDS = ("contract", "beneficiary", "starts_on", "ends_on", "participant")
STIPEND_LIST_FIELDS = ("amount_grosze", "payment_override", "paid")


def monitor_layout(task):
    return task.get("monitor_layout") or ("invoices" if task.get("template_number") == 1 else "none")


class FundsStore:
    def __init__(self, path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sources (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    name_key TEXT NOT NULL UNIQUE
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY,
                    year INTEGER NOT NULL,
                    source_id INTEGER NOT NULL REFERENCES sources(id),
                    template_number INTEGER,
                    code TEXT NOT NULL DEFAULT '',
                    name TEXT NOT NULL,
                    limit_grosze INTEGER NOT NULL DEFAULT 0 CHECK(limit_grosze >= 0),
                    UNIQUE(year, source_id, template_number)
                );
                CREATE TABLE IF NOT EXISTS expense_history (
                    id INTEGER PRIMARY KEY,
                    task_id INTEGER NOT NULL REFERENCES tasks(id),
                    amount_grosze INTEGER NOT NULL CHECK(amount_grosze >= 0),
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS expense_by_task ON expense_history(task_id, id);
            """)
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                CREATE TABLE IF NOT EXISTS dismissed_task_templates (
                    year INTEGER NOT NULL, source_id INTEGER NOT NULL REFERENCES sources(id),
                    template_number INTEGER NOT NULL, PRIMARY KEY(year, source_id, template_number)
                )
            """)
            columns = {column["name"] for column in db.execute("PRAGMA table_info(tasks)")}
            if "position" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN position INTEGER NOT NULL DEFAULT 0")
            if "monitor_layout" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN monitor_layout TEXT")
            if db.execute("SELECT id FROM tasks WHERE position = 0 LIMIT 1").fetchone():
                db.execute("""
                    WITH ordered AS (
                        SELECT id, ROW_NUMBER() OVER (PARTITION BY year, source_id
                                                      ORDER BY position = 0, position, id) AS number
                        FROM tasks
                    )
                    UPDATE tasks SET position = ordered.number FROM ordered WHERE tasks.id = ordered.id
                """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS training_invoices (
                    id INTEGER PRIMARY KEY,
                    task_id INTEGER NOT NULL REFERENCES tasks(id),
                    reservation TEXT NOT NULL DEFAULT '',
                    contract TEXT NOT NULL DEFAULT '',
                    amount_grosze INTEGER NOT NULL DEFAULT 0 CHECK(amount_grosze >= 0),
                    title TEXT NOT NULL DEFAULT '',
                    starts_on TEXT,
                    ends_on TEXT,
                    participant TEXT NOT NULL DEFAULT '',
                    paid INTEGER NOT NULL DEFAULT 0 CHECK(paid IN (0, 1)),
                    CHECK((starts_on IS NULL AND ends_on IS NULL) OR
                          (starts_on IS NOT NULL AND ends_on IS NOT NULL AND starts_on <= ends_on))
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS training_by_task ON training_invoices(task_id, id)")
            db.execute("""
                CREATE TABLE IF NOT EXISTS training_expense_updates (
                    task_id INTEGER PRIMARY KEY REFERENCES tasks(id),
                    updated_at TEXT NOT NULL
                )
            """)
            db.execute("CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            if "planned_payment_date" not in {column["name"] for column in db.execute("PRAGMA table_info(training_invoices)")}:
                db.execute("ALTER TABLE training_invoices ADD COLUMN planned_payment_date TEXT")
            db.execute("""
                CREATE TABLE IF NOT EXISTS screenshot_entries (
                    id INTEGER PRIMARY KEY,
                    task_id INTEGER NOT NULL REFERENCES tasks(id),
                    reference TEXT NOT NULL DEFAULT '',
                    label TEXT NOT NULL DEFAULT '',
                    amount_grosze INTEGER NOT NULL CHECK(amount_grosze >= 0)
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS screenshots_by_task ON screenshot_entries(task_id, id)")
            db.execute("""
                CREATE TABLE IF NOT EXISTS refund_agreements (
                    id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id),
                    contract TEXT NOT NULL DEFAULT '', amount_grosze INTEGER CHECK(amount_grosze >= 0),
                    beneficiary TEXT NOT NULL DEFAULT '', term TEXT NOT NULL DEFAULT '',
                    participant TEXT NOT NULL DEFAULT '', starts_on TEXT, ends_on TEXT,
                    monthly_rate_grosze INTEGER CHECK(monthly_rate_grosze > 0),
                    refund_months INTEGER CHECK(refund_months BETWEEN 3 AND 6)
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS refunds_by_task ON refund_agreements(task_id, id)")
            db.execute("""
                CREATE TABLE IF NOT EXISTS refund_tranches (
                    agreement_id INTEGER NOT NULL REFERENCES refund_agreements(id) ON DELETE CASCADE,
                    position INTEGER NOT NULL CHECK(position > 0), refund_month TEXT,
                    amount_grosze INTEGER CHECK(amount_grosze >= 0), planned_payment_date TEXT,
                    submitted INTEGER NOT NULL DEFAULT 0 CHECK(submitted IN (0, 1)),
                    corrected INTEGER NOT NULL DEFAULT 0 CHECK(corrected IN (0, 1)),
                    paid INTEGER NOT NULL DEFAULT 0 CHECK(paid IN (0, 1)),
                    generated INTEGER NOT NULL DEFAULT 0 CHECK(generated IN (0, 1)),
                    submitted_on TEXT, correction_on TEXT, period_end TEXT,
                    paid_amount_grosze INTEGER CHECK(paid_amount_grosze >= 0),
                    PRIMARY KEY(agreement_id, position)
                )
            """)
            self.migrate_refund_schedule(db)
            db.execute("""
                CREATE TABLE IF NOT EXISTS stipend_agreements (
                    id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id),
                    contract TEXT NOT NULL DEFAULT '', beneficiary TEXT NOT NULL DEFAULT '',
                    participant TEXT NOT NULL DEFAULT '', starts_on TEXT, ends_on TEXT,
                    planner_inputs TEXT, layout TEXT NOT NULL DEFAULT 'stipends',
                    CHECK((starts_on IS NULL AND ends_on IS NULL) OR
                          (starts_on IS NOT NULL AND ends_on IS NOT NULL AND starts_on <= ends_on))
                )
            """)
            if "layout" not in {column["name"] for column in db.execute("PRAGMA table_info(stipend_agreements)")}:
                db.execute("ALTER TABLE stipend_agreements ADD COLUMN layout TEXT NOT NULL DEFAULT 'stipends'")
            db.execute("CREATE INDEX IF NOT EXISTS stipends_by_layout ON stipend_agreements(task_id, layout, id)")
            db.execute("""
                CREATE TABLE IF NOT EXISTS stipend_lists (
                    agreement_id INTEGER NOT NULL REFERENCES stipend_agreements(id) ON DELETE CASCADE,
                    month TEXT NOT NULL, amount_grosze INTEGER CHECK(amount_grosze >= 0),
                    payment_override TEXT, paid INTEGER NOT NULL DEFAULT 0 CHECK(paid IN (0, 1)),
                    amount_manual INTEGER NOT NULL DEFAULT 0 CHECK(amount_manual IN (0, 1)),
                    PRIMARY KEY(agreement_id, month), CHECK(paid=0 OR amount_grosze IS NOT NULL)
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS monitor_expense_updates (
                    task_id INTEGER NOT NULL REFERENCES tasks(id), layout TEXT NOT NULL, updated_at TEXT NOT NULL,
                    PRIMARY KEY(task_id, layout)
                )
            """)
            db.execute("INSERT OR IGNORE INTO sources(name, name_key) VALUES (?, ?)",
                       ("Nieprzypisane", "nieprzypisane"))

    @staticmethod
    def migrate_refund_schedule(db):
        columns = {row["name"] for row in db.execute("PRAGMA table_info(refund_agreements)")}
        add_period = any(field not in columns for field in REFUND_PERIOD_FIELDS)
        tranche_columns = {row["name"] for row in db.execute("PRAGMA table_info(refund_tranches)")}
        for field, declaration in (("generated", "INTEGER NOT NULL DEFAULT 0 CHECK(generated IN (0, 1))"),
                                   ("submitted_on", "TEXT"), ("correction_on", "TEXT"), ("period_end", "TEXT"),
                                   ("paid_amount_grosze", "INTEGER CHECK(paid_amount_grosze >= 0)")):
            if field not in tranche_columns:
                db.execute(f"ALTER TABLE refund_tranches ADD COLUMN {field} {declaration}")
        for field, declaration in (("starts_on", "TEXT"), ("ends_on", "TEXT"),
                                   ("monthly_rate_grosze", "INTEGER CHECK(monthly_rate_grosze > 0)"),
                                   ("refund_months", "INTEGER CHECK(refund_months BETWEEN 3 AND 6)")):
            if field not in columns:
                db.execute(f"ALTER TABLE refund_agreements ADD COLUMN {field} {declaration}")
        if add_period:
            for row in db.execute("SELECT id, task_id, term FROM refund_agreements WHERE term<>''").fetchall():
                try:
                    start, end = parse_refund_period(row["term"])
                except ValueError:
                    continue
                db.execute("UPDATE refund_agreements SET starts_on=?,ends_on=? WHERE id=?", (start, end, row["id"]))
        if "paid_amount_grosze" not in tranche_columns:
            db.execute("UPDATE refund_tranches SET paid_amount_grosze=amount_grosze WHERE paid=1")
        if "paid_amount_grosze" not in tranche_columns or not db.execute(
                "SELECT 1 FROM app_settings WHERE key='refund_schedule_reconciled_0_3_16'").fetchone():
            for row in db.execute("""
                SELECT id, task_id FROM refund_agreements WHERE monthly_rate_grosze IS NOT NULL
                    AND starts_on IS NOT NULL AND refund_months IS NOT NULL
            """).fetchall():
                try:
                    FundsStore.update_refund_schedule(db, row["id"], row["task_id"], False, reconcile_legacy=True)
                except ValueError:
                    continue
            db.execute("INSERT OR IGNORE INTO app_settings(key,value) VALUES ('refund_schedule_reconciled_0_3_16','1')")

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db
        finally:
            db.close()

    def sources(self):
        with self.transaction() as db:
            return db.execute("SELECT id, name FROM sources ORDER BY id").fetchall()

    def setting(self, key, default):
        with self.transaction() as db:
            row = db.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
            return row["value"] if row else default

    def set_setting(self, key, value):
        with self.transaction() as db:
            db.execute("INSERT INTO app_settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (key, str(value)))

    def add_source(self, name):
        name = name.strip()
        with self.transaction() as db:
            return db.execute("INSERT INTO sources(name, name_key) VALUES (?, ?)",
                              (name, name.casefold())).lastrowid

    def clone_year_tasks(self, year, old_source_id, new_source_id):
        """Przypisz kopię widocznych zadań do nowego źródła wraz z pełną ewidencją."""
        child_tables = ("expense_history", "training_invoices", "training_expense_updates", "screenshot_entries",
                        "monitor_expense_updates")
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""
                INSERT OR IGNORE INTO dismissed_task_templates(year, source_id, template_number)
                SELECT year, ?, template_number FROM dismissed_task_templates WHERE year=? AND source_id=?
            """, (new_source_id, year, old_source_id))
            tasks = db.execute("SELECT * FROM tasks WHERE year=? AND source_id=? ORDER BY position,id",
                               (year, old_source_id)).fetchall()
            mapping = {}
            for task in tasks:
                values = dict(task)
                values.pop("id")
                values["source_id"] = new_source_id
                columns = tuple(values)
                cursor = db.execute(f"INSERT INTO tasks ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                                    tuple(values[column] for column in columns))
                mapping[task["id"]] = cursor.lastrowid
            for table in child_tables:
                for old_id, new_id in mapping.items():
                    rows = db.execute(f"SELECT * FROM {table} WHERE task_id=?", (old_id,)).fetchall()
                    for row in rows:
                        values = dict(row)
                        values.pop("id", None)
                        values["task_id"] = new_id
                        columns = tuple(values)
                        db.execute(f"INSERT INTO {table} ({','.join(columns)}) VALUES ({','.join('?' for _ in columns)})",
                                   tuple(values[column] for column in columns))
            for old_id, new_id in mapping.items():
                for agreement in db.execute("SELECT id FROM stipend_agreements WHERE task_id=?", (old_id,)).fetchall():
                    copied_id = db.execute("""
                        INSERT INTO stipend_agreements(task_id,contract,beneficiary,participant,starts_on,ends_on,planner_inputs,layout)
                        SELECT ?,contract,beneficiary,participant,starts_on,ends_on,planner_inputs,layout
                        FROM stipend_agreements WHERE id=?
                    """, (new_id, agreement["id"])).lastrowid
                    db.execute("""
                        INSERT INTO stipend_lists(agreement_id,month,amount_grosze,payment_override,paid,amount_manual)
                        SELECT ?,month,amount_grosze,payment_override,paid,amount_manual FROM stipend_lists WHERE agreement_id=?
                    """, (copied_id, agreement["id"]))
                for agreement in db.execute("SELECT * FROM refund_agreements WHERE task_id=?", (old_id,)).fetchall():
                    copied_id = db.execute("""
                        INSERT INTO refund_agreements(task_id,contract,amount_grosze,beneficiary,term,participant,
                                                      starts_on,ends_on,monthly_rate_grosze,refund_months)
                        SELECT ?,contract,amount_grosze,beneficiary,term,participant,
                               starts_on,ends_on,monthly_rate_grosze,refund_months
                        FROM refund_agreements WHERE id=?
                    """, (new_id, agreement["id"])).lastrowid
                    db.execute("""
                        INSERT INTO refund_tranches(agreement_id,position,refund_month,amount_grosze,planned_payment_date,
                                                   submitted,corrected,paid,generated,submitted_on,correction_on,period_end,
                                                   paid_amount_grosze)
                        SELECT ?,position,refund_month,amount_grosze,planned_payment_date,
                               submitted,corrected,paid,generated,submitted_on,correction_on,period_end,paid_amount_grosze
                        FROM refund_tranches WHERE agreement_id=?
                    """, (copied_id, agreement["id"]))
            return len(mapping)

    def tasks(self, year, source_id):
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self.read_tasks(db, year, source_id)
            templates = {task["template_number"] for task in current}
            templates.update(row[0] for row in db.execute("""
                SELECT template_number FROM dismissed_task_templates WHERE year=? AND source_id=?
            """, (year, source_id)))
            new_templates = [(number, name) for number, name in enumerate(DEFAULT_TASKS, 1)
                             if number not in templates]
            db.executemany("""
                INSERT INTO tasks(year, source_id, template_number, name, position)
                VALUES (?, ?, ?, ?, ?)
            """, ((year, source_id, number, name, position)
                  for position, (number, name) in enumerate(new_templates, len(current) + 1)))
            return self.read_tasks(db, year, source_id)

    def read_tasks(self, db, year, source_id):
        rows = [dict(row) for row in db.execute("""
            SELECT t.*, u.updated_at AS ledger_updated_at,
                   CASE WHEN COALESCE(monitor_layout, CASE WHEN t.template_number=1 THEN 'invoices' END)='invoices'
                        THEN COALESCE(i.engaged_grosze, 0) END AS engaged_grosze,
                   CASE WHEN COALESCE(monitor_layout, CASE WHEN t.template_number=1 THEN 'invoices' END)='invoices'
                        THEN COALESCE(i.ledger_grosze, 0) END AS ledger_grosze
            FROM tasks t
            LEFT JOIN training_expense_updates u ON u.task_id = t.id AND
                COALESCE(monitor_layout, CASE WHEN t.template_number=1 THEN 'invoices' END)='invoices'
            LEFT JOIN (
                SELECT task_id, SUM(amount_grosze) AS engaged_grosze,
                       SUM(CASE WHEN paid = 1 THEN amount_grosze ELSE 0 END) AS ledger_grosze
                FROM training_invoices GROUP BY task_id
            ) i ON i.task_id = t.id
            WHERE t.year = ? AND t.source_id = ?
            ORDER BY t.position, t.id
        """, (year, source_id))]
        for task in rows:
            layout = monitor_layout(task)
            if layout == "refunds":
                agreements = self.read_refunds(db, task["id"])
                entries = [entry for agreement in agreements for entry in split_refund_tranches(agreement)[0]]
                task["engaged_grosze"] = sum(row["amount_grosze"] or 0 for row in agreements)
                task["ledger_grosze"] = sum(paid_refund_amount(entry) for entry in entries)
                task["next_year_grosze"] = sum(entry["amount_grosze"] or 0 for entry in entries
                                               if (entry["refund_month"] or "").startswith(f"{year + 1}-"))
            elif layout in STIPEND_LAYOUTS:
                entries = [entry for agreement in self.read_stipends(db, task["id"], layout)
                           for entry in active_stipend_lists(agreement)]
                task["engaged_grosze"] = sum(entry["amount_grosze"] or 0 for entry in entries)
                task["ledger_grosze"] = sum(entry["amount_grosze"] for entry in entries if entry["paid"])
                task["next_year_grosze"] = sum(entry["amount_grosze"] or 0 for entry in entries
                                               if entry["month"].startswith(f"{year + 1}-"))
            elif layout == "grants":
                task["engaged_grosze"] = db.execute(
                    "SELECT COALESCE(SUM(amount_grosze), 0) FROM screenshot_entries WHERE task_id=?", (task["id"],)
                ).fetchone()[0]
                continue
            else:
                continue
            stamp = db.execute("SELECT updated_at FROM monitor_expense_updates WHERE task_id=? AND layout=?",
                               (task["id"], layout)).fetchone()
            task["ledger_updated_at"] = stamp["updated_at"] if stamp else None
        return rows

    def summary_rows(self, year, source_id):
        with self.transaction() as db:
            db.execute("BEGIN")
            return self.read_tasks(db, year, source_id)

    def apply_edits(self, year, source_id, edits):
        """Zapis pojedynczej edycji lub całego wklejanego zakresu w jednej transakcji."""
        columns = ("code", "name", "limit_grosze", "monitor_layout")
        with self.transaction() as db:
            # Zarezerwuj zapis przed odczytem ostatniej kwoty, także przy dwóch oknach.
            db.execute("BEGIN IMMEDIATE")
            scope = year, source_id
            order = [row["id"] for row in db.execute("""
                SELECT id FROM tasks WHERE year = ? AND source_id = ? ORDER BY position, id
            """, scope)]
            previous_order = order.copy()
            for task_id, changes in edits:
                if "monitor_layout" in changes and changes["monitor_layout"] not in MONITOR_LAYOUTS:
                    raise ValueError("Nieznany układ monitorowania.")
                if task_id is None:
                    task_id = db.execute("""
                        INSERT INTO tasks(year, source_id, code, name, limit_grosze, position, monitor_layout)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                    """, (year, source_id, changes.get("code", ""), changes["name"],
                          changes.get("limit_grosze", 0), len(order) + 1, changes.get("monitor_layout"))).lastrowid
                    order.append(task_id)
                else:
                    if task_id not in order:
                        raise ValueError("Zadanie nie należy do wybranego roku i źródła.")
                    fields = [column for column in columns if column in changes]
                    if fields:
                        assignments = ", ".join(f"{column} = ?" for column in fields)
                        db.execute(f"UPDATE tasks SET {assignments} WHERE id = ? AND year = ? AND source_id = ?",
                                   (*(changes[column] for column in fields), task_id, year, source_id))
                if "position" in changes:
                    position = changes["position"]
                    if not 1 <= position <= len(order):
                        raise ValueError(f"Wpisz liczbę porządkową od 1 do {len(order)}.")
                    order.remove(task_id)
                    order.insert(position - 1, task_id)
            if order != previous_order:
                db.executemany("UPDATE tasks SET position = ? WHERE id = ?",
                               enumerate(order, 1))
            return self.read_tasks(db, year, source_id)

    def delete_task(self, year, source_id, task_id):
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            task = db.execute("SELECT template_number FROM tasks WHERE year=? AND source_id=? AND id=?",
                              (year, source_id, task_id)).fetchone()
            if task is None:
                raise ValueError("Nie znaleziono zadania w wybranym roku i źródle finansowania.")
            if task["template_number"] is not None:
                db.execute("INSERT OR IGNORE INTO dismissed_task_templates VALUES (?, ?, ?)",
                           (year, source_id, task["template_number"]))
            for table in ("expense_history", "training_invoices", "training_expense_updates",
                          "screenshot_entries", "refund_agreements", "stipend_agreements", "monitor_expense_updates"):
                db.execute(f"DELETE FROM {table} WHERE task_id=?", (task_id,))
            db.execute("DELETE FROM tasks WHERE id=?", (task_id,))
            remaining = db.execute("SELECT id FROM tasks WHERE year=? AND source_id=? ORDER BY position,id",
                                   (year, source_id)).fetchall()
            db.executemany("UPDATE tasks SET position=? WHERE id=?",
                           ((position, row["id"]) for position, row in enumerate(remaining, 1)))
            return self.read_tasks(db, year, source_id)

    def training_rows(self, task_id):
        with self.transaction() as db:
            return self.read_training(db, task_id)

    def training_totals(self, task_id):
        """Pobierz sumy z tego samego zakresu rekordów co arkusz zadania."""
        with self.transaction() as db:
            row = db.execute("""
                SELECT COUNT(*) AS count,
                       COALESCE(SUM(amount_grosze), 0) AS engaged_grosze,
                       COALESCE(SUM(CASE WHEN paid = 1 THEN amount_grosze ELSE 0 END), 0) AS paid_grosze
                FROM training_invoices WHERE task_id = ?
            """, (task_id,)).fetchone()
            return dict(row)

    def apply_training_edits(self, task_id, edits):
        allowed = ("reservation", "contract", "amount_grosze", "title", "starts_on", "planned_payment_date",
                   "ends_on", "participant", "paid")
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            self.require_layout(db, task_id, "invoices")
            before = self.read_training(db, task_id)
            for entry_id, changes in edits:
                if entry_id is None:
                    entry_id = db.execute("INSERT INTO training_invoices(task_id) VALUES (?)",
                                          (task_id,)).lastrowid
                fields = [column for column in allowed if column in changes]
                assignments = ", ".join(f"{column} = ?" for column in fields)
                db.execute(f"UPDATE training_invoices SET {assignments} WHERE id = ? AND task_id = ?",
                           (*(changes[column] for column in fields), entry_id, task_id))
            rows = self.read_training(db, task_id)
            paid_before = {row["id"]: row["amount_grosze"] for row in before if row["paid"]}
            paid_after = {row["id"]: row["amount_grosze"] for row in rows if row["paid"]}
            if paid_before != paid_after:
                stamp = datetime.now().astimezone().isoformat(timespec="microseconds")
                db.execute("""
                    INSERT INTO training_expense_updates(task_id, updated_at) VALUES (?, ?)
                    ON CONFLICT(task_id) DO UPDATE SET updated_at = excluded.updated_at
                """, (task_id, stamp))
            return rows

    def delete_training_entries(self, task_id, entry_ids):
        """Usuń wskazane rekordy wyłącznie z arkusza danego zadania."""
        entry_ids = tuple(dict.fromkeys(int(entry_id) for entry_id in entry_ids))
        if not entry_ids:
            return self.training_rows(task_id)
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            before = self.read_training(db, task_id)
            targets = [row for row in before if row["id"] in entry_ids]
            db.executemany("DELETE FROM training_invoices WHERE id = ? AND task_id = ?",
                           ((row["id"], task_id) for row in targets))
            rows = self.read_training(db, task_id)
            paid_before = {row["id"]: row["amount_grosze"] for row in before if row["paid"]}
            paid_after = {row["id"]: row["amount_grosze"] for row in rows if row["paid"]}
            if paid_before != paid_after:
                stamp = datetime.now().astimezone().isoformat(timespec="microseconds")
                db.execute("""
                    INSERT INTO training_expense_updates(task_id, updated_at) VALUES (?, ?)
                    ON CONFLICT(task_id) DO UPDATE SET updated_at = excluded.updated_at
                """, (task_id, stamp))
            return rows

    def read_training(self, db, task_id):
        return db.execute("SELECT * FROM training_invoices WHERE task_id = ? ORDER BY id",
                          (task_id,)).fetchall()

    @staticmethod
    def require_layout(db, task_id, layout):
        task = db.execute("SELECT monitor_layout, template_number FROM tasks WHERE id=?", (task_id,)).fetchone()
        if task is None or monitor_layout(dict(task)) != layout:
            raise ValueError("Zadanie ma obecnie inny układ monitorowania. Otwórz ponownie jego szczegóły.")

    def refund_rows(self, task_id):
        with self.transaction() as db:
            db.execute("BEGIN")
            return self.read_refunds(db, task_id)

    @staticmethod
    def read_refunds(db, task_id):
        rows = {row["id"]: dict(row) | {"tranches": []} for row in db.execute(
            "SELECT * FROM refund_agreements WHERE task_id=? ORDER BY id", (task_id,))}
        for tranche in db.execute("""
            SELECT r.* FROM refund_tranches r JOIN refund_agreements a ON a.id=r.agreement_id
            WHERE a.task_id=? ORDER BY r.agreement_id, r.position
        """, (task_id,)):
            rows[tranche["agreement_id"]]["tranches"].append(dict(tranche))
        return list(rows.values())

    def paid_entries(self, db, task_id, layout):
        if layout == "refunds":
            return sorted((agreement["id"], entry["refund_month"] or "", paid_refund_amount(entry))
                          for agreement in self.read_refunds(db, task_id)
                          for entry in split_refund_tranches(agreement)[0] if entry["paid"])
        return [(agreement["id"], entry["month"], entry["amount_grosze"])
                for agreement in self.read_stipends(db, task_id, layout)
                for entry in active_stipend_lists(agreement) if entry["paid"]]

    def update_monitor_expenses(self, db, task_id, layout, before):
        if before != self.paid_entries(db, task_id, layout):
            db.execute("""
                INSERT INTO monitor_expense_updates(task_id, layout, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(task_id, layout) DO UPDATE SET updated_at=excluded.updated_at
            """, (task_id, layout, datetime.now().astimezone().isoformat(timespec="microseconds")))

    def delete_agreement(self, task_id, agreement_id, layout):
        table = {"refunds": "refund_agreements", INTERNSHIP_LAYOUT: "stipend_agreements",
                 TRAINING_LAYOUT: "stipend_agreements"}.get(layout)
        if table is None:
            raise ValueError("Ten układ nie obsługuje usuwania umów.")
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            self.require_layout(db, task_id, layout)
            before = self.paid_entries(db, task_id, layout)
            if layout in STIPEND_LAYOUTS:
                self.stipend_agreement(db, task_id, agreement_id, layout)
            if not db.execute(f"DELETE FROM {table} WHERE id=? AND task_id=?", (agreement_id, task_id)).rowcount:
                raise ValueError("Nie znaleziono umowy w tym zadaniu.")
            self.update_monitor_expenses(db, task_id, layout, before)

    def apply_refund_edits(self, task_id, edits):
        ids = []
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            self.require_layout(db, task_id, "refunds")
            before = self.paid_entries(db, task_id, "refunds")
            for agreement_id, changes in edits:
                changes = dict(changes)
                if "term" in changes and not any(field in changes for field in REFUND_PERIOD_FIELDS):
                    changes["starts_on"], changes["ends_on"] = parse_refund_period(changes["term"])
                if changes.get("monthly_rate_grosze") is not None and changes["monthly_rate_grosze"] <= 0:
                    raise ValueError("Stawka refundacji musi być większa od zera.")
                if "refund_months" in changes:
                    planned_refund_tranches(None, None, changes["refund_months"])
                if agreement_id is None:
                    agreement_id = db.execute("INSERT INTO refund_agreements(task_id) VALUES (?)", (task_id,)).lastrowid
                    changes.setdefault("refund_months", REFUND_MONTHS_MAX)
                fields = [key for key in dict.fromkeys((*REFUND_FIELDS, *REFUND_PERIOD_FIELDS, *REFUND_PLAN_FIELDS))
                          if key in changes]
                if fields:
                    assignments = ", ".join(f"{field}=?" for field in fields)
                    cursor = db.execute(f"UPDATE refund_agreements SET {assignments} WHERE task_id=? AND id=?",
                                        (*(changes[field] for field in fields), task_id, agreement_id))
                    if not cursor.rowcount:
                        raise ValueError("Nie znaleziono umowy w tym zadaniu.")
                if any(field in changes for field in REFUND_PLAN_FIELDS):
                    self.update_refund_schedule(db, agreement_id, task_id, "monthly_rate_grosze" in changes)
                ids.append(agreement_id)
            self.update_monitor_expenses(db, task_id, "refunds", before)
        return ids

    @staticmethod
    def update_refund_schedule(db, agreement_id, task_id, rate_edited, *, reconcile_legacy=False):
        agreement = db.execute("SELECT * FROM refund_agreements WHERE id=? AND task_id=?",
                               (agreement_id, task_id)).fetchone()
        rate = agreement["monthly_rate_grosze"]
        start = agreement["starts_on"]
        months = agreement["refund_months"]
        end = refund_end(date.fromisoformat(start), months).isoformat() if start and months else None
        if rate is None and not rate_edited:
            if months is not None:
                db.execute("UPDATE refund_agreements SET ends_on=? WHERE id=?", (end, agreement_id))
            return
        plan = {row["refund_month"]: row for row in planned_refund_tranches(rate, start, months)}
        nominal = rate * months if rate is not None and months else None
        if nominal is not None and nominal > 2**63 - 1:
            raise ValueError("Całkowite zaangażowanie przekracza zakres zapisu.")
        db.execute("UPDATE refund_agreements SET amount_grosze=?, ends_on=? WHERE id=?", (nominal, end, agreement_id))
        previous = [dict(row) for row in db.execute("SELECT * FROM refund_tranches WHERE agreement_id=? ORDER BY position",
                                                   (agreement_id,))]
        if not plan and not any(tranche["generated"] for tranche in previous):
            return
        protected, drafts = [], []
        for tranche in previous:
            planned = plan.get(tranche["refund_month"])
            # Starsza wersja mogła oznaczyć opłaconą pozycję planu jako ręczną po ponownym wpisaniu pełnej stawki.
            legacy_full_payment = (reconcile_legacy and planned and tranche["paid"] and tranche["period_end"]
                                   and tranche["amount_grosze"] == rate and planned["amount_grosze"] != rate)
            if tranche["generated"] or legacy_full_payment:
                drafts.append(tranche)
            else:
                protected.append(tranche)
                plan.pop(tranche["refund_month"], None)
        rows = protected
        for tranche in drafts:
            month = tranche["refund_month"]
            if month in plan:
                if tranche["paid"] and tranche["paid_amount_grosze"] is None:
                    tranche["paid_amount_grosze"] = tranche["amount_grosze"]
                rows.append(tranche | plan.pop(month) | {"generated": 1})
            elif any(tranche[field] for field in (*TRANCHE_FLAGS, "submitted_on", "correction_on", "planned_payment_date")):
                rows.append(tranche)
        for tranche in plan.values():
            rows.append(tranche | {"planned_payment_date": None, "submitted_on": None, "correction_on": None,
                                    "submitted": 0, "corrected": 0, "paid": 0, "generated": 1,
                                    "paid_amount_grosze": None})
        rows.sort(key=lambda row: (row["refund_month"] is None, row["refund_month"] or ""))
        db.execute("DELETE FROM refund_tranches WHERE agreement_id=?", (agreement_id,))
        db.executemany("""
            INSERT INTO refund_tranches(agreement_id, position, refund_month, amount_grosze, planned_payment_date,
                                        submitted_on, correction_on, submitted, corrected, paid, generated, period_end,
                                        paid_amount_grosze) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, ((agreement_id, position, *(row[field] for field in TRANCHE_FIELDS), row["generated"], row.get("period_end"),
                row.get("paid_amount_grosze"))
              for position, row in enumerate(rows, 1)))

    def save_refund_tranche(self, task_id, agreement_id, position, changes, *, expected=None):
        changes = dict(changes)
        for flag, field in REFUND_STATUS_DATES.items():
            if field in changes:
                changes[flag] = int(bool(changes[field]))
        fields = tuple(field for field in TRANCHE_FIELDS if field in changes)
        if not fields:
            return
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            self.require_layout(db, task_id, "refunds")
            before = self.paid_entries(db, task_id, "refunds")
            agreement = db.execute("SELECT starts_on, ends_on FROM refund_agreements WHERE id=? AND task_id=?",
                                   (agreement_id, task_id)).fetchone()
            if agreement is None:
                raise ValueError("Nie znaleziono umowy w tym zadaniu.")
            current = db.execute("SELECT * FROM refund_tranches WHERE agreement_id=? AND position=?",
                                 (agreement_id, position)).fetchone()
            actual = dict(current) if current else {}
            if "refund_month" in changes and not refund_month_in_period(changes["refund_month"],
                                                                        agreement["starts_on"], agreement["ends_on"]):
                raise ValueError("Wybierz miesiąc z aktualnego okresu refundacji.")
            if expected is not None:
                defaults = dict.fromkeys(TRANCHE_FIELDS) | dict.fromkeys(TRANCHE_FLAGS, 0)
                if any(actual.get(key, default) != expected.get(key, default) for key, default in defaults.items()):
                    raise ValueError("Transza została zmieniona w innym widoku. Zwiń i ponownie otwórz arkusz zadania.")
            submitted_on = changes.get("submitted_on", actual.get("submitted_on"))
            correction_on = changes.get("correction_on", actual.get("correction_on"))
            if correction_on and submitted_on and correction_on < submitted_on:
                raise ValueError("Data wpływu korekty nie może poprzedzać daty wpływu wniosku.")
            if changes.get("submitted") == 1 and not submitted_on:
                raise ValueError("Wpisz datę wpływu wniosku, aby zaznaczyć złożenie.")
            if changes.get("corrected") == 1 and not correction_on:
                raise ValueError("Wpisz datę wpływu korekty, aby zaznaczyć korektę.")
            if changes.get("submitted") == 0 and submitted_on:
                raise ValueError("Wyczyść datę wpływu wniosku, aby odznaczyć złożenie.")
            if changes.get("corrected") == 0 and correction_on:
                raise ValueError("Wyczyść datę wpływu korekty, aby odznaczyć korektę.")
            if "paid" in fields or ("amount_grosze" in fields and actual.get("paid")):
                paid = changes.get("paid", actual.get("paid"))
                if not paid:
                    changes["paid_amount_grosze"] = None
                elif "amount_grosze" in fields or not actual.get("paid"):
                    changes["paid_amount_grosze"] = changes.get("amount_grosze", actual.get("amount_grosze"))
                if "paid_amount_grosze" in changes:
                    fields += ("paid_amount_grosze",)
            columns = ", ".join(("agreement_id", "position", *fields))
            placeholders = ", ".join("?" for _ in range(len(fields) + 2))
            assignments = ", ".join(f"{field}=excluded.{field}" for field in fields)
            if any(field in changes and changes[field] != actual.get(field)
                   for field in ("refund_month", "amount_grosze")):
                assignments += ", generated=0"
            if "refund_month" in fields and changes["refund_month"] != actual.get("refund_month"):
                assignments += ", period_end=NULL"
            db.execute(f"""
                INSERT INTO refund_tranches({columns}) VALUES ({placeholders})
                ON CONFLICT(agreement_id, position) DO UPDATE SET {assignments}
            """, (agreement_id, position, *(changes[field] for field in fields)))
            db.execute("""
                DELETE FROM refund_tranches WHERE agreement_id=? AND position=? AND refund_month IS NULL
                  AND amount_grosze IS NULL AND planned_payment_date IS NULL AND submitted_on IS NULL AND correction_on IS NULL
                  AND submitted=0 AND corrected=0 AND paid=0
            """, (agreement_id, position))
            saved = db.execute("SELECT * FROM refund_tranches WHERE agreement_id=? AND position=?",
                               (agreement_id, position)).fetchone()
            self.update_monitor_expenses(db, task_id, "refunds", before)
            return dict(saved) if saved else {}

    def stipend_rows(self, task_id, layout=INTERNSHIP_LAYOUT):
        with self.transaction() as db:
            db.execute("BEGIN")
            return self.read_stipends(db, task_id, layout)

    @staticmethod
    def read_stipends(db, task_id, layout):
        rows = {row["id"]: dict(row) | {"lists": []} for row in db.execute(
            "SELECT * FROM stipend_agreements WHERE task_id=? AND layout=? ORDER BY id", (task_id, layout))}
        for entry in db.execute("""
            SELECT s.* FROM stipend_lists s JOIN stipend_agreements a ON a.id=s.agreement_id
            WHERE a.task_id=? AND a.layout=? ORDER BY s.agreement_id, s.month
        """, (task_id, layout)):
            rows[entry["agreement_id"]]["lists"].append(dict(entry))
        return list(rows.values())

    @staticmethod
    def stipend_agreement(db, task_id, agreement_id, layout):
        row = db.execute("SELECT * FROM stipend_agreements WHERE id=? AND task_id=? AND layout=?",
                         (agreement_id, task_id, layout)).fetchone()
        if row is None:
            raise ValueError("Nie znaleziono umowy w tym zadaniu.")
        return dict(row)

    def apply_stipend_edits(self, task_id, edits, *, layout=INTERNSHIP_LAYOUT):
        ids = []
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            self.require_layout(db, task_id, layout)
            before = self.paid_entries(db, task_id, layout)
            for entry_id, changes in edits:
                if entry_id is None:
                    entry_id = db.execute("INSERT INTO stipend_agreements(task_id,layout) VALUES (?,?)",
                                          (task_id, layout)).lastrowid
                agreement = self.stipend_agreement(db, task_id, entry_id, layout)
                start = changes.get("starts_on", agreement["starts_on"])
                end = changes.get("ends_on", agreement["ends_on"])
                earliest = "1900-01-01" if layout == TRAINING_LAYOUT else EARLIEST_STIPEND_DATE
                if (start or end) and (not start or not end or
                                      not earliest <= date.fromisoformat(start).isoformat()
                                      <= date.fromisoformat(end).isoformat() <= LATEST_STIPEND_DATE):
                    first = date.fromisoformat(earliest)
                    raise ValueError(f"Podaj obie daty w poprawnej kolejności od {first:%d.%m.%Y} do 31.12.2099.")
                fields = [key for key in STIPEND_FIELDS if key in changes]
                if fields:
                    assignments = ", ".join(f"{key}=?" for key in fields)
                    db.execute(f"UPDATE stipend_agreements SET {assignments} WHERE id=?",
                               (*(changes[key] for key in fields), entry_id))
                ids.append(entry_id)
            self.update_monitor_expenses(db, task_id, layout, before)
        return ids

    def save_stipend_list(self, task_id, agreement_id, month, changes, *, layout=INTERNSHIP_LAYOUT):
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            self.require_layout(db, task_id, layout)
            agreement = self.stipend_agreement(db, task_id, agreement_id, layout)
            if month not in stipend_months(agreement):
                raise ValueError("Wybierz miesiąc z aktualnego okresu umowy.")
            before = self.paid_entries(db, task_id, layout)
            current = db.execute("SELECT * FROM stipend_lists WHERE agreement_id=? AND month=?",
                                 (agreement_id, month)).fetchone()
            entry = dict(amount_grosze=None, payment_override=None, paid=0, amount_manual=0)
            if current is not None:
                entry.update(dict(current))
            entry.update({key: changes[key] for key in STIPEND_LIST_FIELDS if key in changes})
            if entry["paid"] and entry["amount_grosze"] is None:
                raise ValueError("Wpisz kwotę przed oznaczeniem listy jako zapłaconej.")
            if entry["payment_override"]:
                date.fromisoformat(entry["payment_override"])
            if "amount_grosze" in changes:
                entry["amount_manual"] = int(entry["amount_grosze"] is not None)
            if entry["amount_grosze"] is None and not entry["payment_override"]:
                db.execute("DELETE FROM stipend_lists WHERE agreement_id=? AND month=?", (agreement_id, month))
            else:
                db.execute("""
                    INSERT INTO stipend_lists(agreement_id, month, amount_grosze, payment_override, paid, amount_manual)
                    VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(agreement_id, month) DO UPDATE SET
                    amount_grosze=excluded.amount_grosze, payment_override=excluded.payment_override,
                    paid=excluded.paid, amount_manual=excluded.amount_manual
                """, (agreement_id, month, *(entry[key] for key in (*STIPEND_LIST_FIELDS, "amount_manual"))))
            self.update_monitor_expenses(db, task_id, layout, before)

    def engage_stipend_lists(self, task_id, agreement_id, inputs, amounts, *, layout=INTERNSHIP_LAYOUT,
                             replace_manual=False):
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            self.require_layout(db, task_id, layout)
            agreement = self.stipend_agreement(db, task_id, agreement_id, layout)
            if (inputs["start"], inputs["end"]) != (agreement["starts_on"], agreement["ends_on"]):
                raise ValueError("Okres umowy został zmieniony. Otwórz ponownie kalkulator z arkusza.")
            if not amounts or set(amounts) != set(stipend_months(agreement)) or any(
                not isinstance(amount, int) or amount < 0 for amount in amounts.values()
            ):
                raise ValueError("Kalkulacja musi zawierać kwotę stypendiów dla każdego miesiąca umowy.")
            db.executemany("""
                INSERT INTO stipend_lists(agreement_id, month, amount_grosze) VALUES (?, ?, ?)
                ON CONFLICT(agreement_id, month) DO UPDATE SET amount_grosze=excluded.amount_grosze, amount_manual=0
                WHERE stipend_lists.paid=0 AND (stipend_lists.amount_manual=0 OR ?)
            """, ((agreement_id, month, amount, replace_manual) for month, amount in amounts.items()))
            db.execute("UPDATE stipend_agreements SET planner_inputs=? WHERE id=?",
                       (json.dumps(inputs, ensure_ascii=False), agreement_id))

    def screenshot_rows(self, task_id):
        with self.transaction() as db:
            return db.execute("""
                SELECT id, reference, label, amount_grosze FROM screenshot_entries
                WHERE task_id = ? ORDER BY id
            """, (task_id,)).fetchall()

    def apply_screenshot_edits(self, task_id, edits):
        with self.transaction() as db:
            for entry_id, changes in edits:
                values = changes["reference"], changes["label"], changes["amount_grosze"]
                if entry_id is None:
                    db.execute("""
                        INSERT INTO screenshot_entries(task_id, reference, label, amount_grosze)
                        VALUES (?, ?, ?, ?)
                    """, (task_id, *values))
                else:
                    db.execute("""
                        UPDATE screenshot_entries SET reference = ?, label = ?, amount_grosze = ?
                        WHERE task_id = ? AND id = ?
                    """, (*values, task_id, entry_id))

    def expense_history(self, task_id):
        with self.transaction() as db:
            return db.execute("""
                SELECT amount_grosze, updated_at FROM expense_history
                WHERE task_id = ? ORDER BY id DESC
            """, (task_id,)).fetchall()
