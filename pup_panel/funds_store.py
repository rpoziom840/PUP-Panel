"""Lokalny zapis danych modułu Angażowanie środków."""

from contextlib import contextmanager
from datetime import datetime
import sqlite3

DEFAULT_TASKS = (
    "Szkolenia – faktury",
    "Szkolenia – stypendium",
    "Bon na kształcenie – faktury",
    "Bon na kształcenie – stypendium",
    "Staże – stypendium",
    "Środki na działalność gospodarczą",
)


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
            columns = {column["name"] for column in db.execute("PRAGMA table_info(tasks)")}
            if "position" not in columns:
                db.execute("ALTER TABLE tasks ADD COLUMN position INTEGER NOT NULL DEFAULT 0")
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
            db.execute("INSERT OR IGNORE INTO sources(name, name_key) VALUES (?, ?)",
                       ("Nieprzypisane", "nieprzypisane"))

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
        child_tables = ("expense_history", "training_invoices", "training_expense_updates", "screenshot_entries")
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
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
            return len(mapping)

    def tasks(self, year, source_id):
        with self.transaction() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self.read_tasks(db, year, source_id)
            templates = {task["template_number"] for task in current}
            new_templates = [(number, name) for number, name in enumerate(DEFAULT_TASKS, 1)
                             if number not in templates]
            db.executemany("""
                INSERT INTO tasks(year, source_id, template_number, name, position)
                VALUES (?, ?, ?, ?, ?)
            """, ((year, source_id, number, name, position)
                  for position, (number, name) in enumerate(new_templates, len(current) + 1)))
            return self.read_tasks(db, year, source_id)

    def read_tasks(self, db, year, source_id):
        return [dict(row) for row in db.execute("""
            SELECT t.*, u.updated_at AS ledger_updated_at,
                   CASE WHEN t.template_number = 1 THEN COALESCE(i.engaged_grosze, 0) END AS engaged_grosze,
                   CASE WHEN t.template_number = 1 THEN COALESCE(i.ledger_grosze, 0) END AS ledger_grosze
            FROM tasks t
            LEFT JOIN training_expense_updates u ON u.task_id = t.id
            LEFT JOIN (
                SELECT task_id, SUM(amount_grosze) AS engaged_grosze,
                       SUM(CASE WHEN paid = 1 THEN amount_grosze ELSE 0 END) AS ledger_grosze
                FROM training_invoices GROUP BY task_id
            ) i ON i.task_id = t.id
            WHERE t.year = ? AND t.source_id = ?
            ORDER BY t.position, t.id
        """, (year, source_id))]

    def summary_rows(self, year, source_id):
        with self.transaction() as db:
            db.execute("BEGIN")
            return self.read_tasks(db, year, source_id)

    def apply_edits(self, year, source_id, edits):
        """Zapis pojedynczej edycji lub całego wklejanego zakresu w jednej transakcji."""
        columns = ("code", "name", "limit_grosze")
        with self.transaction() as db:
            # Zarezerwuj zapis przed odczytem ostatniej kwoty, także przy dwóch oknach.
            db.execute("BEGIN IMMEDIATE")
            scope = year, source_id
            order = [row["id"] for row in db.execute("""
                SELECT id FROM tasks WHERE year = ? AND source_id = ? ORDER BY position, id
            """, scope)]
            previous_order = order.copy()
            for task_id, changes in edits:
                if task_id is None:
                    task_id = db.execute("""
                        INSERT INTO tasks(year, source_id, code, name, limit_grosze, position)
                        VALUES (?, ?, ?, ?, ?, ?)
                    """, (year, source_id, changes.get("code", ""), changes["name"],
                          changes.get("limit_grosze", 0), len(order) + 1)).lastrowid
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
            if db.execute("SELECT id FROM tasks WHERE id = ? AND template_number = 1",
                          (task_id,)).fetchone() is None:
                raise ValueError("Nie można zapisać pozycji w tym arkuszu.")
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
