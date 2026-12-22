"""Dane o prawie do zasiłku w kalkulacji stażu, bez identyfikowania uczestników."""

from datetime import date, timedelta

from PySide6.QtCore import QDate, QEvent, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
    QPushButton, QSpinBox, QTableWidget, QVBoxLayout,
)


BENEFIT_VARIANTS = {"basic": "Podstawowy (100%)", "increased": "Podwyższony (120%)"}
BENEFIT_RATE_KEYS = {
    "basic": ("benefit_grosze", "benefit_after_90_grosze"),
    "increased": ("benefit_increased_grosze", "benefit_increased_after_90_grosze"),
}
BENEFIT_PHASES = {"first": "Pierwsze 90 dni", "later": "Po pierwszych 90 dniach", "both": "Zmiana stawki w okresie"}
COUNT_FIELDS = ("participants", "insured", "accident_insured")
DATE_UNSET = QDate(1900, 1, 1)


def benefit_count_problem(groups, inputs):
    """Sprawdza też, czy ubezpieczeni mieszczą się w pozostałej części grupy."""
    totals = [sum(group[key] for group in groups) for key in COUNT_FIELDS]
    remaining = [inputs[key] - value for key, value in zip(COUNT_FIELDS, totals)]
    if not remaining[0] >= remaining[1] >= remaining[2] >= 0:
        return "Liczebności grup z prawem do zasiłku i ich ubezpieczeń nie zgadzają się z parametrami stażu."
    return ""


def benefit_overlap(group, month):
    """Zwraca odcinki porównania w miesiącu, z rozdzieleniem pierwszych 90 dni."""
    start = max(month["period_start"], group["start"] or month["period_start"])
    end = min(month["period_end"], group["end"] or month["period_end"])
    if start > end:
        return ()
    phase = group["phase"]
    if not (group["start"] and group["end"] and group["variant"] and phase):
        return None
    first, later = BENEFIT_RATE_KEYS[group["variant"]]
    if phase == "first":
        return ((start, end, first),)
    if phase == "later":
        return ((start, end, later),)
    transition = group["transition"]
    if not transition:
        return None
    if transition <= start:
        return ((start, end, later),)
    if transition > end:
        return ((start, end, first),)
    previous_day = (date.fromisoformat(transition) - timedelta(days=1)).isoformat()
    return ((start, previous_day, first), (transition, end, later))


class OptionalBenefitDate(QDateEdit):
    def __init__(self, value, suggested_date):
        super().__init__()
        self.suggested_date = suggested_date
        self.setDateRange(DATE_UNSET, QDate(2099, 12, 31))
        self.setCalendarPopup(True)
        self.setDisplayFormat("dd.MM.yyyy")
        self.setSpecialValueText("Nie podano")
        self.setDate(QDate.fromString(value, "yyyy-MM-dd") if value else DATE_UNSET)
        self.setToolTip("Naciśnij Delete w polu daty, aby wyczyścić wartość.")
        self.calendarWidget().installEventFilter(self)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Delete:
            self.setDate(DATE_UNSET)
            event.accept()
            return
        super().keyPressEvent(event)

    def eventFilter(self, watched, event):
        if watched == self.calendarWidget() and event.type() == QEvent.Type.Show and self.date() == DATE_UNSET:
            watched.setCurrentPage(self.suggested_date.year(), self.suggested_date.month())
        return super().eventFilter(watched, event)


class InternshipBenefitsDialog(QDialog):
    def __init__(self, parent, inputs):
        super().__init__(parent)
        self.inputs = inputs
        self.groups = inputs["benefit_groups"]
        self.setObjectName("internshipBenefitsDialog")
        self.setWindowTitle("Prawo do zasiłku podczas stażu")
        self.resize(1060, 350)
        layout = QVBoxLayout(self)
        instruction = QLabel("Wpisz dane ustalone przy rejestracji. Jeden wiersz obejmuje osoby z takim samym "
                             "okresem i rodzajem zasiłku. Puste daty lub niewybrana stawka oznaczają koszt niepełny.")
        instruction.setWordWrap(True)
        layout.addWidget(instruction)
        self.none = QCheckBox("Potwierdzam, że żaden uczestnik nie ma prawa do zasiłku w planowanym okresie stażu")
        layout.addWidget(self.none)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(("Osoby", "Z E/R", "Z wypadkową", "Prawo od", "Prawo do",
                                              "Rodzaj zasiłku", "Okres stawki", "Po 90 dniach od"))
        self.table.verticalHeader().setDefaultSectionSize(38)
        for column, width in enumerate((60, 64, 97, 124, 124, 173, 194, 132)):
            self.table.setColumnWidth(column, width)
        layout.addWidget(self.table)
        actions = QHBoxLayout()
        self.add = QPushButton("Dodaj grupę")
        self.remove = QPushButton("Usuń grupę")
        actions.addWidget(self.add)
        actions.addWidget(self.remove)
        actions.addStretch()
        layout.addLayout(actions)
        self.error = QLabel()
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Zastosuj")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        buttons.accepted.connect(self.apply_groups)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        for group in self.groups or ():
            self.append_group(group)
        self.add.clicked.connect(self.add_group)
        self.remove.clicked.connect(self.remove_group)
        self.none.toggled.connect(self.update_controls)
        self.table.currentCellChanged.connect(self.update_controls)
        self.none.setChecked(self.groups == [])
        self.update_controls()

    def update_controls(self, *_):
        editable = not self.none.isChecked()
        self.table.setEnabled(editable)
        self.add.setEnabled(editable)
        self.remove.setEnabled(editable and self.table.currentRow() >= 0)

    def remove_group(self):
        if self.table.currentRow() >= 0:
            self.table.removeRow(self.table.currentRow())
        self.update_controls()

    def add_group(self):
        already_added = [sum(group[key] for group in self.read_groups()) for key in COUNT_FIELDS]
        remaining = [self.inputs[key] - used for key, used in zip(COUNT_FIELDS, already_added)]
        if remaining[0] <= 0:
            self.error.setText("Wszyscy uczestnicy są już ujęci w grupach.")
            return
        self.error.clear()
        self.append_group({"participants": 1, "insured": int(remaining[1] > 0),
                           "accident_insured": int(remaining[2] > 0 and remaining[1] > 0)})
        self.table.setCurrentCell(self.table.rowCount() - 1, 0)

    def append_group(self, group):
        row = self.table.rowCount()
        self.table.insertRow(row)
        counts = []
        for column, key in enumerate(COUNT_FIELDS):
            spin = QSpinBox()
            spin.setRange(1 if column == 0 else 0, counts[-1].value() if counts else 10000)
            spin.setValue(group[key])
            if counts:
                counts[-1].valueChanged.connect(spin.setMaximum)
            counts.append(spin)
            self.table.setCellWidget(row, column, spin)
        suggested_date = QDate.fromString(self.inputs["start"], "yyyy-MM-dd")
        for column, key in ((3, "start"), (4, "end"), (7, "transition")):
            field = OptionalBenefitDate(group.get(key), suggested_date)
            field.setAccessibleName(self.table.horizontalHeaderItem(column).text())
            self.table.setCellWidget(row, column, field)
        for column, key, options in ((5, "variant", BENEFIT_VARIANTS), (6, "phase", BENEFIT_PHASES)):
            combo = QComboBox()
            combo.addItem("Nie ustalono", None)
            for value, label in options.items():
                combo.addItem(label, value)
            combo.setCurrentIndex(max(0, combo.findData(group.get(key))))
            self.table.setCellWidget(row, column, combo)
        phase = self.table.cellWidget(row, 6)
        transition = self.table.cellWidget(row, 7)
        phase.currentIndexChanged.connect(lambda *_: transition.setEnabled(phase.currentData() == "both"))
        transition.setEnabled(phase.currentData() == "both")

    def read_groups(self):
        groups = []
        for row in range(self.table.rowCount()):
            fields = [self.table.cellWidget(row, column) for column in range(self.table.columnCount())]
            group = {key: fields[index].value() for index, key in enumerate(COUNT_FIELDS)}
            for index, key in ((3, "start"), (4, "end"), (7, "transition")):
                value = fields[index].date()
                group[key] = value.toString("yyyy-MM-dd") if value != DATE_UNSET and fields[index].isEnabled() else None
            group.update(variant=fields[5].currentData(), phase=fields[6].currentData())
            groups.append(group)
        return groups

    def apply_groups(self):
        groups = [] if self.none.isChecked() else self.read_groups()
        problem = benefit_count_problem(groups, self.inputs)
        if problem:
            self.error.setText(problem)
            return
        for index, group in enumerate(groups, 1):
            if group["start"] and group["end"] and group["end"] < group["start"]:
                self.error.setText(f"Grupa {index}. Koniec prawa do zasiłku nie może poprzedzać początku.")
                return
            if group["phase"] == "both" and group["transition"] and group["start"] and group["end"]:
                if not group["start"] < group["transition"] <= group["end"]:
                    self.error.setText(f"Grupa {index}. Wskaż datę przejścia na stawkę po 90 dniach wewnątrz okresu.")
                    return
        self.groups = groups if groups or self.none.isChecked() else None
        self.accept()
