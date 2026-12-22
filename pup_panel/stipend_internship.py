"""Planowanie kosztów stypendium za staż organizowany przez PUP."""

from datetime import date, timedelta
from decimal import Decimal
import json
import sqlite3

from PySide6.QtCore import QDate, QSignalBlocker, Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDateEdit, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout,
    QHeaderView, QLabel, QLayout, QLineEdit, QMessageBox, QPushButton, QScrollArea, QSpinBox, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from .report_export import ReportColumn, TableReport, export_report_file, format_amount
from .stipend_calculator import (
    ACCENT, RAIL, RATE_LABELS, StipendPlannerPage, StipendStore, display_date, months_between, qdate_to_date,
)
from .stipend_engine import contribution_for_person, internship_stipend


TITLE = "Planowanie stypendium stażowego"
CALCULATION_KIND = "internship"
BENEFIT_KEYS = ("benefit_grosze", "internship_percent")
CONTRIBUTIONS = (
    ("pension_percent", "pension"),
    ("disability_percent", "disability"),
    ("accident_percent", "accident"),
)
MONEY_FIELDS = ("person", "stipends", "pension", "disability", "accident", "zus", "cost")
COLUMNS = (ReportColumn("Miesiąc", 17), ReportColumn("Okres stażu", 26), ReportColumn("Dni", 7),
           ReportColumn("Wymiar", 10), ReportColumn("Stypendium na osobę", 21, True),
           ReportColumn("Stypendia razem", 18, True), ReportColumn("Emerytalna", 15, True),
           ReportColumn("Rentowa", 14, True), ReportColumn("Wypadkowa", 14, True),
           ReportColumn("ZUS razem", 16, True), ReportColumn("Łączny koszt", 17, True))
LEGAL_BASIS = "Dz.U. 2026 poz. 1575, art. 118, 224 ust. 1 pkt 1, 235, 237 i 254."


def rate_change_days(store):
    changes = set()
    rates = store.rate_history()
    snapshots = []
    for rate in rates:
        if snapshot := rate.get("approved_snapshot"):
            try:
                snapshots.append(json.loads(snapshot))
            except json.JSONDecodeError:
                continue
    relevant = (*BENEFIT_KEYS, *(key for key, _ in CONTRIBUTIONS))
    for rate in (*rates, *snapshots):
        if rate["key"] not in relevant:
            continue
        changes.add(rate["valid_from"])
        if rate["valid_to"] and rate["valid_to"] < "9999-12-31":
            changes.add((date.fromisoformat(rate["valid_to"]) + timedelta(days=1)).isoformat())
    return changes


def plan_month(store, month, inputs, changes):
    start, end = month["period_start"], month["period_end"]
    days = [start, *sorted(day for day in changes if start < day <= end)]
    daily_rates = [store.rates_for(day, planning_fallback=True) for day in days]
    used = {}
    issues = []

    def rate_for(key):
        rates = [values.get(key) for values in daily_rates]
        if any(rate is None for rate in rates) or (
                key == "accident_percent" and any(rate.get("estimated") for rate in rates)):
            issues.append(f"Brak zatwierdzonej stawki „{RATE_LABELS[key]}” na cały okres w miesiącu.")
            return None
        if len({Decimal(rate["value"]) for rate in rates}) > 1:
            issues.append(f"Zmiana stawki „{RATE_LABELS[key]}” w trakcie miesiąca. Sprawdź ten miesiąc oddzielnie.")
            return None
        estimated = any(rate.get("estimated") for rate in rates)
        used[key] = rates[0] | {"estimated": estimated}
        if estimated:
            issues.append(f"Oszacowano „{RATE_LABELS[key]}” na podstawie ostatniej zatwierdzonej stawki.")
        return rates[0]["value"]

    benefit, percent = [rate_for(key) for key in BENEFIT_KEYS]
    amounts = dict.fromkeys(MONEY_FIELDS)
    hours, limit = Decimal(inputs["hours"]), inputs["limit"]
    if benefit is not None and percent is not None:
        try:
            person = internship_stipend(int(Decimal(benefit)), hours, limit, percent=percent,
                                        days_in_period=None if month["full_month"] else month["days"])
            amounts.update(person=person, stipends=person * inputs["participants"])
        except ValueError as error:
            issues.append(str(error))
    for key, field in CONTRIBUTIONS:
        insured = inputs["accident_insured"] if field == "accident" else inputs["insured"]
        if insured == 0:
            amounts[field] = 0
        else:
            rate = rate_for(key)
            if rate is not None and amounts["person"] is not None:
                amounts[field] = contribution_for_person(amounts["person"], rate) * insured
    components = [amounts[field] for _, field in CONTRIBUTIONS]
    if all(value is not None for value in components):
        amounts["zus"] = sum(components)
    if amounts["stipends"] is not None and amounts["zus"] is not None:
        amounts["cost"] = amounts["stipends"] + amounts["zus"]
    return month | amounts | {"dimension": f"{100 * hours / limit:.2f}".replace(".", ",") + " %",
                              "issues": issues, "rates": used}


def period_text(row):
    start = display_date(date.fromisoformat(row["period_start"]))
    end = display_date(date.fromisoformat(row["period_end"]))
    return f"{start} – {end}"


def planned_total(rows, field):
    values = [row[field] for row in rows if row[field] is not None]
    return (sum(values) if values else None, bool(rows) and len(values) == len(rows))


def money_text(amount):
    return format_amount(amount) + " zł" if amount is not None else "—"


class StipendInternshipPlanner(StipendPlannerPage):
    def __init__(self, parent=None, *, back=None, store_path=None):
        super().__init__(parent)
        self.store = StipendStore(store_path)
        self.back = back
        self.calculation_id = None
        self.rows = []
        self.setObjectName("stipendInternshipPlanner")
        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
        content = QWidget()
        content.setObjectName("internshipContent")
        scroll.setWidget(content)
        root = QVBoxLayout(content)
        root.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        root.addLayout(self._toolbar())

        top = QHBoxLayout()
        top.addWidget(self._parameters(), 55)
        top.addWidget(self._summary(), 45)
        root.addLayout(top)

        panel = self._panel("Harmonogram miesięczny", "internshipSchedulePanel")
        self.schedule = QTableWidget(0, len(COLUMNS))
        self.schedule.setHorizontalHeaderLabels([column.title for column in COLUMNS])
        self.schedule.verticalHeader().hide()
        self.schedule.setAlternatingRowColors(True)
        self.schedule.setMinimumHeight(155)
        self.schedule.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.schedule.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        header = self.schedule.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        for index, width in enumerate((94, 158, 43, 62, 126, 110, 89, 77, 90, 90, 98)):
            header.resizeSection(index, width)
        panel.layout_widget.layout().addWidget(self.schedule)
        root.addWidget(panel, 1)

        actions = QHBoxLayout()
        actions.addWidget(QLabel("Planowanie kosztów • dane lokalne"))
        actions.addStretch()
        calculate = QPushButton("Oblicz")
        calculate.setObjectName("secondaryAction")
        calculate.clicked.connect(self.calculate)
        save = QPushButton("Zapisz kalkulację")
        save.setObjectName("primaryAction")
        save.clicked.connect(self.save_calculation)
        actions.addWidget(calculate)
        actions.addWidget(save)
        outer.addLayout(actions)
        self.start.dateChanged.connect(self.dates_changed)
        self.end.dateChanged.connect(self.calculate)
        self.limit.currentIndexChanged.connect(self.limit_changed)
        self.hours.valueChanged.connect(self.calculate)
        self.participants.valueChanged.connect(self.participants_changed)
        self.insured.valueChanged.connect(self.insured_changed)
        self.accident_insured.valueChanged.connect(self.calculate)
        self.saved_combo.activated.connect(self.open_saved)
        self.clear_form()

    def _toolbar(self):
        bar = QHBoxLayout()
        back = self._action("Powrót", "back.svg")
        back.clicked.connect(self.go_back)
        bar.addWidget(back)
        heading = QVBoxLayout()
        title = QLabel(TITLE)
        title.setObjectName("pageTitle")
        heading.addWidget(title)
        subtitle = QLabel("Szacowanie kosztów stażu o stałym wymiarze tygodniowym")
        subtitle.setObjectName("pageSubtitle")
        heading.addWidget(subtitle)
        self.saved_combo = QComboBox()
        self.saved_combo.setMaximumWidth(260)
        heading.addWidget(self.saved_combo)
        bar.addLayout(heading, 1)
        for text, icon, callback in (
                ("Stawki\ni wskaźniki", "rates.svg", self.open_rates),
                ("Wyczyść", "clear.svg", self.clear_form),
                ("Raport\nExcel", "excel.svg", lambda: self.export("xlsx")),
                ("Raport\nPDF", "pdf.svg", lambda: self.export("pdf"))):
            button = self._action(text, icon)
            button.clicked.connect(callback)
            bar.addWidget(button)
        return bar

    def _parameters(self):
        panel = self._panel("Parametry stażu", "internshipParameters")
        content = QWidget()
        grid = QGridLayout(content)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setVerticalSpacing(4)
        self.title = QLineEdit()
        self.title.setPlaceholderText("Nazwa stażu")
        self.start, self.end = QDateEdit(), QDateEdit()
        for field in (self.start, self.end):
            field.setDateRange(QDate(2025, 6, 1), QDate(2099, 12, 31))
            field.setDisplayFormat("dd.MM.yyyy")
            field.setCalendarPopup(True)
        self.participants, self.insured, self.accident_insured = QSpinBox(), QSpinBox(), QSpinBox()
        self.participants.setRange(1, 10000)
        self.limit = QComboBox()
        self.limit.addItem("Standardowe 40 godz.", 40)
        self.limit.addItem("Skrócona norma 35 godz.", 35)
        self.limit.setToolTip("35 godz. przy umiarkowanym lub znacznym stopniu niepełnosprawności (art. 118 ust. 1).")
        self.hours = QDoubleSpinBox()
        self.hours.setKeyboardTracking(False)
        self.hours.setDecimals(2)
        self.hours.setSuffix(" godz.")
        self.hours.setToolTip("Stały planowany wymiar tygodniowy w każdym miesiącu. Użyj osobnych kalkulacji dla grup o różnym wymiarze.")
        self.insured.setToolTip("Liczba osób, za które PUP ma opłacać składki emerytalne i rentowe.")
        self.accident_insured.setToolTip("Spośród osób z ubezpieczeniem emerytalnym i rentowym wskaż te objęte składką wypadkową.")
        form_fields = (("Nazwa stażu", self.title, 0, 0), ("Rozpoczęcie", self.start, 1, 0),
                       ("Zakończenie", self.end, 1, 2), ("Uczestnicy", self.participants, 2, 0),
                       ("Maksimum tygodniowe", self.limit, 2, 2), ("Godziny w tygodniu", self.hours, 3, 0),
                       ("Osoby ze składkami E/R", self.insured, 3, 2),
                       ("W tym ze składką wypadkową", self.accident_insured, 4, 0))
        for text, field, row, column in form_fields:
            label = QLabel(text)
            label.setObjectName("mutedText")
            label.setBuddy(field)
            grid.setRowMinimumHeight(row, max(grid.rowMinimumHeight(row), field.sizeHint().height()))
            grid.addWidget(label, row, column)
            grid.addWidget(field, row, column + 1, 1, 3 if field is self.title else 1)
        panel.layout_widget.layout().addWidget(content, 0, Qt.AlignmentFlag.AlignTop)
        return panel

    def _summary(self):
        panel = self._panel("Podsumowanie planowanych kosztów", "internshipSummary")
        self.summary_labels = {}
        for field, text in (("stipends", "Stypendia"), ("zus", "Składki ZUS"), ("cost", "Łączny koszt")):
            self.summary_labels[field] = self._summary_card(panel.layout_widget, text,
                                                            ACCENT if field == "cost" else RAIL,
                                                            emphasis=field == "cost")
        self.notes = QLabel()
        self.notes.setWordWrap(True)
        self.notes.setObjectName("mutedText")
        panel.layout_widget.layout().addWidget(self.notes)
        return panel

    def dates_changed(self, *_):
        with QSignalBlocker(self.end):
            self.end.setMinimumDate(self.start.date())
        self.calculate()

    def limit_changed(self, *_):
        with QSignalBlocker(self.hours):
            was_full = self.hours.value() == self.hours.maximum()
            self.hours.setRange(20, self.limit.currentData())
            if was_full:
                self.hours.setValue(self.hours.maximum())
        self.calculate()

    def participants_changed(self, *_):
        with QSignalBlocker(self.insured):
            self._resize_count(self.insured, self.participants.value())
        self.insured_changed()

    def insured_changed(self, *_):
        with QSignalBlocker(self.accident_insured):
            self._resize_count(self.accident_insured, self.insured.value())
        self.calculate()

    @staticmethod
    def _resize_count(field, maximum):
        was_all = field.value() == field.maximum()
        field.setMaximum(maximum)
        if was_all:
            field.setValue(maximum)

    def inputs(self):
        return {"start": self.start.date().toString("yyyy-MM-dd"), "end": self.end.date().toString("yyyy-MM-dd"),
                "title": self.title.text().strip(), "participants": self.participants.value(),
                "hours": f"{self.hours.value():.2f}", "limit": self.limit.currentData(),
                "insured": self.insured.value(), "accident_insured": self.accident_insured.value()}

    def set_inputs(self, values):
        widgets = (self.start, self.end, self.limit, self.hours, self.participants, self.insured, self.accident_insured)
        blockers = [QSignalBlocker(widget) for widget in widgets]
        self.title.setText(values.get("title", ""))
        self.start.setDate(QDate.fromString(values["start"], "yyyy-MM-dd"))
        self.end.setMinimumDate(self.start.date())
        self.end.setDate(QDate.fromString(values["end"], "yyyy-MM-dd"))
        self.limit.setCurrentIndex(self.limit.findData(values["limit"]))
        self.hours.setRange(20, values["limit"])
        self.hours.setValue(float(values["hours"]))
        self.participants.setValue(values["participants"])
        self.insured.setMaximum(self.participants.value())
        self.insured.setValue(values["insured"])
        self.accident_insured.setMaximum(self.insured.value())
        self.accident_insured.setValue(values["accident_insured"])
        for blocker in blockers:
            blocker.unblock()

    def calculate(self, *_):
        inputs = self.inputs()
        periods = months_between(qdate_to_date(self.start.date()), qdate_to_date(self.end.date()))
        changes = rate_change_days(self.store)
        self.rows = [plan_month(self.store, month, inputs, changes) for month in periods]
        self.render()

    def render(self):
        self.schedule.setRowCount(len(self.rows) + 1)
        incomplete = []
        estimated = []
        for index, row in enumerate(self.rows):
            values = (row["label"].capitalize(), period_text(row), str(row["days"]), row["dimension"],
                      *(money_text(row[key]) for key in MONEY_FIELDS))
            references = [f"{RATE_LABELS[key]} · {money_text(int(rate['value'])) if key == 'benefit_grosze' else rate['value'] + ' %'}"
                          for key, rate in row["rates"].items()]
            detail = "\n".join((*row["issues"], *references))
            for column, value in enumerate(values):
                self._put(index, column, value, note=detail)
            if row["cost"] is None:
                incomplete.append(row["label"])
            if any(rate.get("estimated") for rate in row["rates"].values()):
                estimated.append(row["label"])
        totals = ["RAZEM", "", str(sum(row["days"] for row in self.rows)), "", ""]
        for field in MONEY_FIELDS[1:]:
            total, complete = planned_total(self.rows, field)
            text = money_text(total)
            if not complete:
                text = text + " (częściowo)" if total is not None else "niepełny" if field in ("zus", "cost") else "—"
            totals.append(text)
            if field in self.summary_labels:
                self.summary_labels[field].setText(text)
        for column, value in enumerate(totals):
            self._put(len(self.rows), column, value, total=True)
        status = []
        if incomplete:
            status.append(f"Braki w kalkulacji: {len(incomplete)} mies. Najedź na wiersz, aby zobaczyć szczegóły.")
        if estimated:
            status.append(f"Ostatnie znane stawki użyto szacunkowo w {len(estimated)} mies.")
        self.notes.setText(" ".join(status) or "Wynik dla podanego planu stażu.")

    def _put(self, row, column, text, *, note="", total=False):
        item = QTableWidgetItem(text)
        if column >= 2:
            item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        item.setToolTip(note)
        if total:
            item.setBackground(QBrush(QColor("#173456")))
            font = item.font()
            font.setBold(True)
            item.setFont(font)
        self.schedule.setItem(row, column, item)

    def clear_form(self):
        current = QDate.currentDate()
        self.calculation_id = None
        self.set_inputs({"start": current.toString("yyyy-MM-dd"), "end": current.addMonths(3).addDays(-1).toString("yyyy-MM-dd"),
                         "participants": 1, "hours": "40.00", "limit": 40, "insured": 1, "accident_insured": 1})
        self.reload_saved()
        self.calculate()

    def reload_saved(self):
        self.saved_combo.clear()
        self.saved_combo.addItem("Nowa kalkulacja", None)
        for entry in self.store.calculations(kind=CALCULATION_KIND):
            self.saved_combo.addItem(f"{entry['title']} • v{entry['version_no']} • {entry['start_date']}", entry["id"])
        self.saved_combo.setCurrentIndex(max(0, self.saved_combo.findData(self.calculation_id)))

    def open_saved(self, index):
        calculation_id = self.saved_combo.itemData(index)
        if not calculation_id:
            self.clear_form()
            return
        data = self.store.calculation(calculation_id, kind=CALCULATION_KIND)
        if data:
            self.calculation_id = calculation_id
            self.set_inputs(data["inputs"])
            self.rows = data["rows"]
            self.render()

    def save_calculation(self):
        inputs = self.inputs()
        if not inputs["title"]:
            QMessageBox.warning(self, "Brak nazwy", "Podaj nazwę stażu.")
            return
        payload = {"inputs": inputs, "rows": self.rows, "engine_version": "0.3.7"}
        try:
            self.calculation_id = self.store.save_calculation(self.calculation_id, inputs["title"], inputs["start"],
                                                              inputs["end"], payload, kind=CALCULATION_KIND)
            self.reload_saved()
            self.notes.setText(self.notes.text() + " Zapisano lokalnie.")
        except (OSError, sqlite3.Error) as error:
            QMessageBox.warning(self, "Nie zapisano kalkulacji", str(error))

    def open_rates(self):
        self.show_rate_register()
        self.calculate()

    def report(self):
        inputs = self.inputs()
        rows = tuple((row["label"].capitalize(), period_text(row), row["days"], row["dimension"],
                      *(row[key] for key in MONEY_FIELDS)) for row in self.rows)
        totals = ("RAZEM", "", sum(row["days"] for row in self.rows), "", None,
                  *(planned_total(self.rows, field)[0] for field in MONEY_FIELDS[1:]))
        metadata = (("Nazwa stażu", inputs["title"]), ("Uczestnicy", str(inputs["participants"])),
                    ("Wymiar tygodniowy", f"{inputs['hours'].replace('.', ',')} / {inputs['limit']} godz."),
                    ("Osoby ze składkami E/R", str(inputs["insured"])),
                    ("Osoby ze składką wypadkową", str(inputs["accident_insured"])),
                    ("Podstawa prawna stypendium", LEGAL_BASIS),
                    ("Braki i szacunki", "\n".join(f"{row['label']}: {' '.join(row['issues'])}"
                                                  for row in self.rows if row["issues"]) or "—"))
        return TableReport(TITLE, metadata, COLUMNS, rows, totals)

    def export(self, extension):
        try:
            export_report_file(self, self.report(), extension, f"Planowanie stażu {self.title.text().strip()}")
        except (OSError, ValueError, ImportError) as error:
            QMessageBox.warning(self, "Błąd raportu", str(error))
