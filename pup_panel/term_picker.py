"""Kalendarz edycji okresu szkolenia."""

from datetime import date

from PySide6.QtCore import QDate
from PySide6.QtWidgets import (
    QButtonGroup, QCalendarWidget, QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
    QLineEdit, QRadioButton, QVBoxLayout,
)


class TermPicker(QDialog):
    def __init__(self, parent, start=None, end=None, *, title="Termin szkolenia"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(390)
        layout = QVBoxLayout(self)
        self.dates = []
        self.target = QButtonGroup(self)
        for index, (caption, value) in enumerate((("Początek", start), ("Koniec", end))):
            row = QHBoxLayout()
            radio = QRadioButton(caption)
            self.target.addButton(radio, index)
            row.addWidget(radio)
            editor = QLineEdit()
            editor.setAccessibleName(f"{title} – {caption.lower()}")
            editor.setPlaceholderText("DD.MM.RRRR")
            if value:
                editor.setText(date.fromisoformat(value).strftime("%d.%m.%Y"))
            editor.editingFinished.connect(self.sync_calendar)
            row.addWidget(editor, 1)
            self.dates.append(editor)
            layout.addLayout(row)
        self.target.button(0).setChecked(True)
        self.target.idClicked.connect(lambda index: self.sync_calendar())
        self.calendar = QCalendarWidget()
        self.calendar.setGridVisible(True)
        self.calendar.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        self.calendar.clicked.connect(self.pick)
        self.calendar.activated.connect(self.pick)
        layout.addWidget(self.calendar)
        self.error = QLabel()
        self.error.setObjectName("budgetMessage")
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Zatwierdź")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        buttons.addButton("Wyczyść daty", QDialogButtonBox.ButtonRole.ResetRole).clicked.connect(self.clear)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.sync_calendar()

    def pick(self, chosen):
        self.dates[self.target.checkedId()].setText(chosen.toString("dd.MM.yyyy"))

    def read_date(self, editor):
        raw = editor.text().strip()
        for pattern in ("dd.MM.yyyy", "yyyy-MM-dd"):
            chosen = QDate.fromString(raw, pattern)
            if chosen.isValid():
                return chosen
        return QDate()

    def sync_calendar(self):
        chosen = self.read_date(self.dates[self.target.checkedId()])
        if chosen.isValid():
            self.calendar.setSelectedDate(chosen)

    def clear(self):
        for editor in self.dates:
            editor.clear()

    def accept(self):
        if not any(editor.text().strip() for editor in self.dates):
            self.term = ""
            self.period = None, None
        else:
            start, end = (self.read_date(editor) for editor in self.dates)
            if not start.isValid() or not end.isValid():
                self.error.setText("Wprowadź obie daty w formacie DD.MM.RRRR.")
                self.error.show()
                return
            if end < start:
                self.error.setText("Data końcowa nie może poprzedzać daty początkowej.")
                self.error.show()
                return
            self.term = f"{start.toString('dd.MM.yyyy')} – {end.toString('dd.MM.yyyy')}"
            self.period = start.toString("yyyy-MM-dd"), end.toString("yyyy-MM-dd")
        super().accept()
