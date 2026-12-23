"""Planowanie kosztów stypendium za staż organizowany przez PUP."""

from datetime import date, timedelta
from decimal import Decimal
import json
import sqlite3
from textwrap import fill

from PySide6.QtCore import QDate, QSignalBlocker, Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDateEdit, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSpinBox,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .report_export import ReportColumn, TableReport, export_report_file, format_amount
from .stipend_calculator import (
    ACCENT, RAIL, RATE_LABELS, StipendPlannerPage, StipendStore, display_date, months_between, qdate_to_date,
)
from .stipend_engine import (
    INTERNSHIP_MIN_HOURS, INTERNSHIP_REDUCED_HOURS, INTERNSHIP_STANDARD_HOURS,
    contribution_for_person, internship_monthly_stipend, internship_period_stipend,
)
from .stipend_internship_benefits import (
    BENEFIT_PHASES, BENEFIT_RATE_KEYS, BENEFIT_VARIANTS, COUNT_FIELDS, InternshipBenefitsDialog,
    benefit_count_problem, benefit_overlap,
)
from .stipend_schedule import EARLIEST_STIPEND_DATE, LATEST_STIPEND_DATE


TITLE = "Planowanie stypendium stażowego"
CALCULATION_KIND = "internship"
BENEFIT_KEYS = ("benefit_grosze", "internship_percent")
UNKNOWN_BENEFIT = "Nie potwierdzono, czy uczestnicy mają prawo do zasiłku."
CONTRIBUTIONS = (
    ("pension_percent", "pension"),
    ("disability_percent", "disability"),
    ("accident_percent", "accident"),
)
MONEY_FIELDS = ("person", "stipends", "benefit_adjustment", "pension", "disability", "accident", "zus", "cost")
COLUMNS = (ReportColumn("Miesiąc", 17), ReportColumn("Okres stażu", 26), ReportColumn("Dni", 7),
           ReportColumn("Wymiar", 10), ReportColumn("Na osobę (bez podwyższenia)", 27, True),
           ReportColumn("Stypendia razem", 18, True), ReportColumn("Podwyższenie", 17, True),
           ReportColumn("Emerytalna", 15, True),
           ReportColumn("Rentowa", 14, True), ReportColumn("Wypadkowa", 14, True),
           ReportColumn("ZUS razem", 16, True), ReportColumn("Łączny koszt", 17, True))
LEGAL_BASIS = "Dz.U. 2026 poz. 1575, art. 118, 224, 234 ust. 3 w zw. z art. 235, art. 237 i 254."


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
    relevant = {*BENEFIT_KEYS, *(key for keys in BENEFIT_RATE_KEYS.values() for key in keys),
                *(key for key, _ in CONTRIBUTIONS)}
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
    daily_rates = {day: store.rates_for(day, planning_fallback=True) for day in days}
    used = {}
    issues = []
    missing_rates = set()

    def rate_for(key, *, period=None):
        if period:
            first, last = period
            rates = [daily_rates[max(day for day in days if day <= first)].get(key)]
            rates.extend(daily_rates[day].get(key) for day in days if first < day <= last)
        else:
            rates = [values.get(key) for values in daily_rates.values()]
        strict = period or key == "accident_percent"
        if any(rate is None or (strict and rate.get("estimated")) for rate in rates):
            missing_rates.add(key)
            message = f"Brak zatwierdzonej stawki „{RATE_LABELS[key]}” na cały okres w miesiącu."
            if message not in issues:
                issues.append(message)
            return None
        if len({Decimal(rate["value"]) for rate in rates}) > 1:
            issues.append(f"Zmiana stawki „{RATE_LABELS[key]}” w trakcie miesiąca. Sprawdź ten miesiąc oddzielnie.")
            return None
        estimated = any(rate.get("estimated") for rate in rates)
        used[key] = rates[0] | {"estimated": estimated or used.get(key, {}).get("estimated", False)}
        if estimated:
            issues.append(f"Oszacowano „{RATE_LABELS[key]}” na podstawie ostatniej zatwierdzonej stawki.")
        return rates[0]["value"]

    benefit, percent = [rate_for(key) for key in BENEFIT_KEYS]
    amounts = dict.fromkeys(MONEY_FIELDS)
    hours, limit = Decimal(inputs["hours"]), inputs["limit"]
    groups = inputs["benefit_groups"]
    group_problem = benefit_count_problem(groups, inputs) if groups is not None else UNKNOWN_BENEFIT
    benefit_incomplete = bool(group_problem)
    overlaps = []
    if group_problem:
        issues.append(group_problem)
    else:
        for index, group in enumerate(groups, 1):
            periods = benefit_overlap(group, month)
            if periods is None:
                issues.append(f"Grupa {index}. Uzupełnij okres i stawkę zasiłku.")
                benefit_incomplete = True
                continue
            accepted = []
            for first, last, key in periods:
                floor = rate_for(key, period=(first, last))
                if floor is None:
                    benefit_incomplete = True
                    continue
                days_of_benefit = (date.fromisoformat(last) - date.fromisoformat(first)).days + 1
                full_month = month["full_month"] and days_of_benefit == month["days"]
                accepted.append((None if full_month else days_of_benefit, int(Decimal(floor))))
            if accepted:
                overlaps.append((group, tuple(accepted)))
    adjusted_groups = []
    if benefit is not None and percent is not None:
        try:
            monthly = internship_monthly_stipend(int(Decimal(benefit)), hours, limit, percent=percent)
            period_days = None if month["full_month"] else month["days"]
            person = internship_period_stipend(monthly, period_days)
            adjusted_groups = [(group, internship_period_stipend(monthly, period_days, benefit_periods=periods))
                               for group, periods in overlaps]
            increase = sum((amount - person) * group["participants"] for group, amount in adjusted_groups)
            amounts.update(person=person, benefit_adjustment=increase if increase or not benefit_incomplete else None,
                           stipends=person * inputs["participants"] + increase)
        except ValueError as error:
            issues.append(str(error))
    for key, field in CONTRIBUTIONS:
        count_key = "accident_insured" if field == "accident" else "insured"
        insured = inputs[count_key]
        if insured == 0:
            amounts[field] = 0
        else:
            rate = rate_for(key)
            if rate is not None and amounts["person"] is not None:
                standard = contribution_for_person(amounts["person"], rate)
                increase = sum((contribution_for_person(amount, rate) - standard) * group[count_key]
                               for group, amount in adjusted_groups)
                amounts[field] = standard * insured + increase
    components = [amounts[field] for _, field in CONTRIBUTIONS]
    if all(value is not None for value in components):
        amounts["zus"] = sum(components)
    if amounts["stipends"] is not None and amounts["zus"] is not None:
        amounts["cost"] = amounts["stipends"] + amounts["zus"]
    return month | amounts | {"dimension": f"{100 * hours / limit:.2f}".replace(".", ",") + " %",
                              "issues": issues, "rates": used, "missing_rates": sorted(missing_rates),
                              "benefit_incomplete": benefit_incomplete}


def period_text(row):
    start = display_date(date.fromisoformat(row["period_start"]))
    end = display_date(date.fromisoformat(row["period_end"]))
    return f"{start} – {end}"


def planned_total(rows, field):
    values = [row[field] for row in rows if row[field] is not None]
    benefit_incomplete = any(row.get("benefit_incomplete") for row in rows)
    return (sum(values) if values else None, bool(rows) and len(values) == len(rows) and not benefit_incomplete)


def money_text(amount):
    return format_amount(amount) + " zł" if amount is not None else "—"


class StipendInternshipPlanner(StipendPlannerPage):
    def __init__(self, parent=None, *, back=None, store_path=None, agreement=None, engage=None):
        super().__init__(parent)
        self.store = StipendStore(store_path)
        self.back = back
        self.agreement = agreement
        self.engage = engage
        self.calculation_id = None
        self.benefit_groups = None
        self.rows = []
        self.setObjectName("stipendInternshipPlanner")
        scroll = QScrollArea()
        scroll.setObjectName("internshipScroll")
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
        content = QWidget()
        content.setObjectName("internshipContent")
        scroll.setWidget(content)
        root = QVBoxLayout(content)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        root.addWidget(self._toolbar())

        upper = QWidget()
        upper.setObjectName("internshipUpper")
        upper.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        top = QHBoxLayout(upper)
        top.setContentsMargins(0, 0, 0, 0)
        top.addWidget(self._parameters(), 55)
        top.addWidget(self._summary(), 45)
        root.addWidget(upper)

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
        for index, width in enumerate((94, 156, 43, 62, 169, 110, 102, 89, 77, 90, 90, 98)):
            header.resizeSection(index, width)
        self.schedule.horizontalHeaderItem(6).setToolTip("Zwiększenie stypendiów ze względu na prawo do zasiłku")
        panel.layout_widget.layout().addWidget(self.schedule)
        root.addWidget(panel, 1)

        actions = QHBoxLayout()
        actions.addWidget(QLabel("Planowanie kosztów • dane lokalne"))
        actions.addStretch()
        calculate = QPushButton("Oblicz")
        calculate.setObjectName("secondaryAction")
        calculate.clicked.connect(self.calculate)
        save = QPushButton("Angażuj" if self.engage else "Zapisz kalkulację")
        save.setObjectName("primaryAction")
        save.clicked.connect(self.engage_calculation if self.engage else self.save_calculation)
        actions.addWidget(calculate)
        actions.addWidget(save)
        outer.addLayout(actions)
        self.start.dateChanged.connect(self.dates_changed)
        self.end.dateChanged.connect(self.calculate)
        self.reduced_norm.toggled.connect(self.update_weekly_hours)
        self.hours.valueChanged.connect(self.calculate)
        self.participants.valueChanged.connect(self.participants_changed)
        self.insured.valueChanged.connect(self.insured_changed)
        self.accident_insured.valueChanged.connect(self.calculate)
        self.saved_combo.activated.connect(self.open_saved)
        self.reset_inputs()
        if self.agreement and self.agreement.get("planner_inputs"):
            self.set_inputs(self.inputs() | json.loads(self.agreement["planner_inputs"]) | {
                "start": self.agreement["starts_on"], "end": self.agreement["ends_on"],
            })
        self.calculate()

    def _toolbar(self):
        toolbar = QWidget()
        toolbar.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        bar = QHBoxLayout(toolbar)
        bar.setContentsMargins(0, 0, 0, 0)
        back = self._action("Powrót", "back.svg")
        back.clicked.connect(self.go_back)
        bar.addWidget(back)
        description = QWidget()
        heading = QVBoxLayout(description)
        heading.setContentsMargins(0, 0, 0, 0)
        title = QLabel(TITLE)
        title.setObjectName("pageTitle")
        heading.addWidget(title)
        subtitle = QLabel("Szacowanie kosztów stażu o stałym wymiarze tygodniowym")
        subtitle.setObjectName("pageSubtitle")
        heading.addWidget(subtitle)
        self.saved_combo = QComboBox()
        self.saved_combo.setMaximumWidth(260)
        if self.agreement:
            scope = QLabel(f"Nr umowy  {self.agreement['contract'] or '—'}")
            scope.setTextFormat(Qt.TextFormat.PlainText)
            scope.setObjectName("pageSubtitle")
            heading.addWidget(scope)
            self.saved_combo.hide()
        else:
            heading.addWidget(self.saved_combo)
        bar.addWidget(description, 1)
        for text, icon, callback in (
                ("Stawki\ni wskaźniki", "rates.svg", self.open_rates),
                ("Wyczyść", "clear.svg", self.clear_form),
                ("Raport\nExcel", "excel.svg", lambda: self.export("xlsx")),
                ("Raport\nPDF", "pdf.svg", lambda: self.export("pdf"))):
            button = self._action(text, icon)
            button.clicked.connect(callback)
            bar.addWidget(button)
        return toolbar

    def _parameters(self):
        panel = self._panel("Parametry stażu", "internshipParameters")
        content = QWidget(panel.layout_widget)
        grid = QGridLayout(content)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        self.title = QLineEdit(content)
        self.title.setPlaceholderText("Nazwa stażu")
        self.start, self.end = QDateEdit(content), QDateEdit(content)
        for field in (self.start, self.end):
            field.setDateRange(QDate.fromString(EARLIEST_STIPEND_DATE, "yyyy-MM-dd"),
                               QDate.fromString(LATEST_STIPEND_DATE, "yyyy-MM-dd"))
            field.setDisplayFormat("dd.MM.yyyy")
            field.setCalendarPopup(True)
            if self.agreement:
                field.setEnabled(False)
                field.setToolTip("Zmień okres stażu w arkuszu umowy.")
        self.participants, self.insured, self.accident_insured = QSpinBox(content), QSpinBox(content), QSpinBox(content)
        self.participants.setRange(1, 10000)
        self.reduced_norm = QCheckBox("Umiarkowany lub znaczny stopień niepełnosprawności", content)
        self.reduced_norm.setToolTip("Zaznacz, jeśli ta norma dotyczy całej grupy. Dla grup o różnych normach użyj osobnych kalkulacji.")
        self.hours_range = QLabel(content)
        self.hours_range.setObjectName("mutedText")
        self.hours = QDoubleSpinBox(content)
        self.hours.setKeyboardTracking(False)
        self.hours.setDecimals(2)
        self.hours.setSuffix(" godz.")
        self.hours.setToolTip("Stały planowany wymiar tygodniowy w każdym miesiącu. Użyj osobnych kalkulacji dla grup o różnym wymiarze.")
        self.insured.setToolTip("Liczba osób, za które PUP ma opłacać składki emerytalne i rentowe.")
        self.accident_insured.setToolTip("Spośród osób z ubezpieczeniem emerytalnym i rentowym wskaż te objęte składką wypadkową.")
        form_fields = (("Nazwa stażu", self.title, 0, 0), ("Rozpoczęcie", self.start, 1, 0),
                       ("Zakończenie", self.end, 1, 2), ("Uczestnicy", self.participants, 2, 0),
                       ("Godziny w tygodniu", self.hours, 2, 2), ("Osoby ze składkami E/R", self.insured, 4, 0),
                       ("W tym ze składką wypadkową", self.accident_insured, 4, 2))
        for text, field, row, column in form_fields:
            label = QLabel(text)
            label.setObjectName("mutedText")
            label.setBuddy(field)
            # Wysokość edytora wynika z czcionki, także przed pierwszym przeliczeniem stylu Qt.
            field.setMaximumHeight(field.fontMetrics().height() + 24)
            grid.addWidget(label, row, column)
            grid.addWidget(field, row, column + 1, 1, 3 if field is self.title else 1)
        grid.addWidget(self.reduced_norm, 3, 0, 1, 3)
        grid.addWidget(self.hours_range, 3, 3)
        self.benefit_button = QPushButton("Prawo do zasiłku…")
        self.benefit_button.setObjectName("secondaryAction")
        self.benefit_button.clicked.connect(self.edit_benefits)
        self.benefit_status = QLabel()
        self.benefit_status.setObjectName("mutedText")
        grid.addWidget(self.benefit_button, 5, 0)
        grid.addWidget(self.benefit_status, 5, 1, 1, 3)
        grid.setRowStretch(6, 1)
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
        self.notes.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.notes.setObjectName("mutedText")
        panel.layout_widget.layout().addWidget(self.notes)
        panel.layout_widget.layout().addStretch()
        return panel

    def dates_changed(self, *_):
        with QSignalBlocker(self.end):
            self.end.setMinimumDate(self.start.date())
        self.calculate()

    def weekly_limit(self):
        return INTERNSHIP_REDUCED_HOURS if self.reduced_norm.isChecked() else INTERNSHIP_STANDARD_HOURS

    def show_hours_range(self):
        self.hours_range.setText(f"Zakres: {INTERNSHIP_MIN_HOURS}–{self.weekly_limit()} godz.")

    def update_weekly_hours(self, *_):
        with QSignalBlocker(self.hours):
            was_full = self.hours.value() == self.hours.maximum()
            self.hours.setRange(INTERNSHIP_MIN_HOURS, self.weekly_limit())
            if was_full:
                self.hours.setValue(self.hours.maximum())
        self.show_hours_range()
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
                "hours": f"{self.hours.value():.2f}", "limit": self.weekly_limit(),
                "insured": self.insured.value(), "accident_insured": self.accident_insured.value(),
                "benefit_groups": self.benefit_groups}

    def set_inputs(self, values):
        widgets = (self.start, self.end, self.reduced_norm, self.hours, self.participants, self.insured, self.accident_insured)
        blockers = [QSignalBlocker(widget) for widget in widgets]
        self.title.setText(values.get("title", ""))
        self.start.setDate(QDate.fromString(values["start"], "yyyy-MM-dd"))
        self.end.setMinimumDate(self.start.date())
        self.end.setDate(QDate.fromString(values["end"], "yyyy-MM-dd"))
        self.reduced_norm.setChecked(values.get("limit") == INTERNSHIP_REDUCED_HOURS)
        self.hours.setRange(INTERNSHIP_MIN_HOURS, self.weekly_limit())
        self.hours.setValue(float(values["hours"]))
        self.show_hours_range()
        self.participants.setValue(values["participants"])
        self.insured.setMaximum(self.participants.value())
        self.insured.setValue(values["insured"])
        self.accident_insured.setMaximum(self.insured.value())
        self.accident_insured.setValue(values["accident_insured"])
        self.benefit_groups = values.get("benefit_groups")
        for blocker in blockers:
            blocker.unblock()

    def calculate(self, *_):
        inputs = self.inputs()
        periods = months_between(qdate_to_date(self.start.date()), qdate_to_date(self.end.date()))
        changes = rate_change_days(self.store)
        self.rows = [plan_month(self.store, month, inputs, changes) for month in periods]
        self.render()

    def edit_benefits(self):
        dialog = InternshipBenefitsDialog(self, self.inputs())
        if dialog.exec():
            self.benefit_groups = dialog.groups
            self.calculate()

    def render(self):
        self.schedule.setRowCount(len(self.rows) + 1)
        if self.benefit_groups is None:
            self.benefit_status.setText("Nie potwierdzono")
        else:
            eligible = sum(group["participants"] for group in self.benefit_groups)
            self.benefit_status.setText(f"Osoby z prawem do zasiłku: {eligible}")
        incomplete = []
        incomplete_benefit = []
        estimated = []
        for index, row in enumerate(self.rows):
            values = (row["label"].capitalize(), period_text(row), str(row["days"]), row["dimension"],
                      *(money_text(row[key]) for key in MONEY_FIELDS))
            references = [f"{RATE_LABELS[key]} · {money_text(int(rate['value'])) if key.endswith('_grosze') else rate['value'] + ' %'}"
                          for key, rate in row["rates"].items()]
            detail = "\n".join((*row["issues"], *references))
            for column, value in enumerate(values):
                self._put(index, column, value, note=detail)
            if row["cost"] is None:
                incomplete.append(row["label"])
            if row.get("benefit_incomplete"):
                incomplete_benefit.append(row["label"])
            if any(rate.get("estimated") for rate in row["rates"].values()):
                estimated.append(row["label"])
        totals = ["RAZEM", "", str(sum(row["days"] for row in self.rows)), "", ""]
        total_details = {}
        for field in MONEY_FIELDS[1:]:
            total, complete = planned_total(self.rows, field)
            text = money_text(total)
            if not complete:
                total_details[field] = "Wynik częściowy. Szczegóły w podpowiedziach wierszy."
                if total is None and field in ("zus", "cost"):
                    text = "niepełny"
            totals.append(text)
            if field in self.summary_labels:
                if total is not None and not complete:
                    text = f"{text} (częściowo)"
                if field == "cost" and incomplete_benefit and total is not None:
                    text = f"{money_text(total)} (koszt niepełny)"
                self.summary_labels[field].setText(text)
        notes_by_column = {index + 4: total_details.get(field, "") for index, field in enumerate(MONEY_FIELDS)}
        for column, value in enumerate(totals):
            self._put(len(self.rows), column, value, note=notes_by_column.get(column, ""), total=True)
        status = []
        missing_rates = {key for row in self.rows for key in row.get("missing_rates", ())}
        for row in self.rows:
            if "missing_rates" not in row:
                missing_rates.update(key for key, label in RATE_LABELS.items() if any(
                    issue.startswith(f"Brak zatwierdzonej stawki „{label}”") for issue in row["issues"]))
        missing_rates = sorted(missing_rates,
                               key=lambda key: (key != "accident_percent", RATE_LABELS[key]))
        if missing_rates:
            labels = ", ".join(RATE_LABELS[key].rsplit(" (", 1)[0].lower() for key in missing_rates)
            status.append(fill(f"Brak zatwierdzonych stawek: {labels}.", width=56))
        if incomplete:
            status.append(f"Braki w kosztach: {len(incomplete)} mies.")
        if incomplete_benefit:
            status.append(f"Niepełne dane o zasiłku: {len(incomplete_benefit)} mies.")
        if estimated:
            status.append(f"Stawki szacunkowe: {len(estimated)} mies.")
        self.notes.setText("\n".join(status) or "Wynik dla podanego planu stażu.")
        self.notes.setToolTip("Szczegóły braków i użytych stawek są dostępne po najechaniu na wiersz harmonogramu."
                              if status else "")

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

    def reset_inputs(self):
        current = QDate.currentDate()
        self.calculation_id = None
        values = {"start": current.toString("yyyy-MM-dd"), "end": current.addMonths(3).addDays(-1).toString("yyyy-MM-dd"),
                  "participants": 1, "hours": str(INTERNSHIP_STANDARD_HOURS), "insured": 1, "accident_insured": 1}
        if self.agreement:
            values.update(start=self.agreement["starts_on"], end=self.agreement["ends_on"],
                          title=self.agreement["beneficiary"])
        self.set_inputs(values)
        if not self.agreement:
            self.reload_saved()

    def clear_form(self):
        self.reset_inputs()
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
            self.rows = [row if "benefit_adjustment" in row else row | {
                "benefit_adjustment": None, "benefit_incomplete": True,
                "issues": [*row["issues"], UNKNOWN_BENEFIT],
            } for row in data["rows"]]
            self.render()

    def save_calculation(self):
        inputs = self.inputs()
        if not inputs["title"]:
            QMessageBox.warning(self, "Brak nazwy", "Podaj nazwę stażu.")
            return
        payload = {"inputs": inputs, "rows": self.rows, "engine_version": "0.3.10"}
        try:
            self.calculation_id = self.store.save_calculation(self.calculation_id, inputs["title"], inputs["start"],
                                                              inputs["end"], payload, kind=CALCULATION_KIND)
            self.reload_saved()
            self.notes.setText(self.notes.text() + "\nZapisano lokalnie.")
        except (OSError, sqlite3.Error) as error:
            QMessageBox.warning(self, "Nie zapisano kalkulacji", str(error))

    def engage_calculation(self):
        self.calculate()
        if not planned_total(self.rows, "stipends")[1]:
            QMessageBox.warning(self, "Niepełna kalkulacja",
                                "Uzupełnij dane niezbędne do wyliczenia stypendiów we wszystkich miesiącach. "
                                "Szczegóły braków są w harmonogramie.")
            return
        month_rates = ((row["label"], row["rates"]) for row in self.rows)
        if not self.confirm_estimated_stipends(self.estimated_stipend_details(month_rates, BENEFIT_KEYS)):
            return
        try:
            saved = self.engage(self.inputs(), {row["key"]: row["stipends"] for row in self.rows})
        except (ValueError, OSError, sqlite3.Error, OverflowError) as error:
            QMessageBox.warning(self, "Nie zapisano list", str(error))
            return
        if saved is not False:
            self.go_back()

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
                    ("Prawo do zasiłku", self.benefit_status.text()),
                    ("Grupy z prawem do zasiłku", self.benefit_report_details()),
                    ("Kompletność", "Koszt niepełny" if not planned_total(self.rows, "cost")[1] else "Kompletna kalkulacja"),
                    ("Podstawa prawna stypendium", LEGAL_BASIS),
                    ("Braki i szacunki", "\n".join(f"{row['label']}: {' '.join(row['issues'])}"
                                                  for row in self.rows if row["issues"]) or "—"))
        if self.agreement:
            metadata = (("Nr umowy", self.agreement["contract"]), ("Beneficjent", self.agreement["beneficiary"]),
                        ("Uczestnik", self.agreement["participant"])) + metadata
        return TableReport(TITLE, metadata, COLUMNS, rows, totals)

    def benefit_report_details(self):
        groups = self.benefit_groups or ()
        return "\n".join(
            f"{group['participants']} os. (E/R: {group['insured']}; wypadkowa: {group['accident_insured']}), "
            f"{self.report_date(group['start'])} – {self.report_date(group['end'])}, "
            f"{BENEFIT_VARIANTS.get(group['variant'], 'nieustalony rodzaj')}, "
            f"{BENEFIT_PHASES.get(group['phase'], 'nieustalony okres stawki')}"
            + (f" od {self.report_date(group['transition'])}" if group['phase'] == 'both' else "")
            for group in groups
        ) or "—"

    @staticmethod
    def report_date(value):
        return display_date(date.fromisoformat(value)) if value else "nie podano"

    def export(self, extension):
        try:
            export_report_file(self, self.report(), extension, f"Planowanie stażu {self.title.text().strip()}")
        except (OSError, ValueError, ImportError) as error:
            QMessageBox.warning(self, "Błąd raportu", str(error))
