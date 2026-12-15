"""Przegląd, import i porównanie obrazów ze schowka."""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
import sqlite3
import unicodedata

from PySide6.QtCore import QEvent, QRect, QSignalBlocker, QThreadPool, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QHeaderView, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSplitter, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget, QMessageBox,
    QStyle, QStyleOptionButton,
)

from .funds_grid import parse_amount
from .local_ocr import OcrWorker, RecognizedRow, recognize_rows
from .report_export import ReportColumn, TableReport, export_report_file, format_amount

SELECT, SOURCE, REFERENCE, LABEL, AMOUNT = range(5)
EXTRA_START = 5
SELECT = 0
REVIEW_ROLE = Qt.ItemDataRole.UserRole + 1
STATUS_COLORS = {
    "Zgodna": ("#203e36", "#caecdb"),
    "Różnica kwotowa": ("#55432a", "#ffe4a8"),
    "Niedopasowana": ("#4d3441", "#ffe0e8"),
    "Tylko w ewidencji": ("#4d3441", "#ffe0e8"),
    "Potencjalny duplikat": ("#51422e", "#ffe4a8"),
    "Nowa pozycja": ("#233c51", "#d9ecfb"),
}


@dataclass(frozen=True)
class CaptureRecord:
    id: int
    reference: str
    label: str
    amount: int | None
    participant: str = ""


@dataclass(frozen=True)
class CaptureAdapter:
    reference_label: str
    description_label: str
    targets: tuple[tuple[str, str], ...]
    load: Callable[[str], list[CaptureRecord]]
    save: Callable[[str, list[tuple[CaptureRecord | None, CaptureValue]]], None]
    parser: Callable = recognize_rows
    extra_columns: tuple[tuple[str, str], ...] = ()
    tab_name: str = "Arkusz szczegółowy"
    source_name: str = ""
    year: str = ""


@dataclass(frozen=True)
class CaptureValue:
    reference: str
    label: str
    amount: int | None
    extra: tuple[tuple[str, str], ...] = ()

    @property
    def key(self):
        return normalize(self.reference) or normalize(self.label)

    @property
    def pair(self):
        return normalize(self.reference), normalize(self.label)


def normalize(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def resolve(value, records):
    ref, label = value.pair
    codes = [record for record in records if ref and normalize(record.reference) == ref]
    names = [record for record in records if label and normalize(record.label) == label]
    if len(codes) == 1:
        return codes[0], False
    if len(codes) > 1:
        matches = [record for record in codes if label and normalize(record.label) == label]
        return (matches[0], False) if len(matches) == 1 else (None, True)
    candidates = [record for record in names if not ref or not normalize(record.reference)]
    if len(candidates) == 1:
        return candidates[0], False
    return None, bool(names)


def compare_rows(values, records):
    results = []
    matched = set()
    seen = set()
    for value in values:
        record, ambiguous = resolve(value, records)
        if record is None:
            status = "Potencjalny duplikat" if ambiguous else "Niedopasowana"
            current = None
        else:
            matched.add(record.id)
            current = record.amount
            status = ("Niedopasowana" if value.amount is None else
                      "Zgodna" if current == value.amount else "Różnica kwotowa")
        if value in seen:
            status = "Potencjalny duplikat"
        seen.add(value)
        participant = dict(value.extra).get("participant") or (record.participant if record else "")
        results.append((status, value.reference, value.label, value.amount, current, participant))
    for record in records:
        if record.id not in matched:
            results.append(("Tylko w ewidencji", record.reference, record.label, None, record.amount,
                            record.participant))
    return results


def import_rows(values, records):
    edits = []
    identities = set()
    for value in values:
        if value.amount is None:
            raise ValueError(f"Uzupełnij kwotę przed zapisem: {value.reference or value.label}.")
        record, ambiguous = resolve(value, records)
        source_text = dict(value.extra).get("source_text", "")
        key = ("saved", record.id) if record is not None else ("new", value.key or normalize(source_text))
        if ambiguous or key in identities:
            raise ValueError(f"Rozstrzygnij duplikat przed zapisem: {value.reference or value.label}.")
        identities.add(key)
        edits.append((record, value))
    return edits


def readonly(text):
    item = QTableWidgetItem(text)
    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return item


def tint(item, status):
    if status in STATUS_COLORS:
        background, foreground = STATUS_COLORS[status]
        item.setBackground(QBrush(QColor(background)))
        item.setForeground(QBrush(QColor(foreground)))


class SelectionHeader(QHeaderView):
    select_all_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.state = Qt.CheckState.Unchecked
        self.setSectionsClickable(True)
        self.setMinimumSectionSize(118)

    def paintSection(self, painter, rect, logical_index):
        if logical_index != SELECT:
            super().paintSection(painter, rect, logical_index)
            return
        painter.save()
        super().paintSection(painter, rect, logical_index)
        label = "Zaznacz"
        box = self.style().pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth)
        gap = self.fontMetrics().horizontalAdvance(" ")
        label_width = self.fontMetrics().horizontalAdvance(label)
        start = rect.left() + max(3, (rect.width() - box - gap - label_width) // 2)
        option = QStyleOptionButton()
        option.rect = QRect(start, rect.top() + (rect.height() - box) // 2, box, box)
        option.state = QStyle.StateFlag.State_Enabled
        if self.state == Qt.CheckState.Checked:
            option.state |= QStyle.StateFlag.State_On
        elif self.state == Qt.CheckState.PartiallyChecked:
            option.state |= QStyle.StateFlag.State_NoChange
        else:
            option.state |= QStyle.StateFlag.State_Off
        self.style().drawControl(QStyle.ControlElement.CE_CheckBox, option, painter)
        painter.drawText(QRect(start + box + gap, rect.top(), label_width + 2, rect.height()),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, label)
        painter.restore()

    def check_rect(self, rect):
        box = self.style().pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth)
        label_width = self.fontMetrics().horizontalAdvance("Zaznacz")
        gap = self.fontMetrics().horizontalAdvance(" ")
        start = rect.left() + max(3, (rect.width() - box - gap - label_width) // 2)
        return QRect(start, rect.top() + (rect.height() - box) // 2, box, box)

    def update_state(self, rows, selected):
        if not rows or selected == 0:
            state = Qt.CheckState.Unchecked
        elif selected == rows:
            state = Qt.CheckState.Checked
        else:
            state = Qt.CheckState.PartiallyChecked
        if state != self.state:
            self.state = state
            self.viewport().update(self.sectionViewportPosition(SELECT), 0,
                                   self.sectionSize(SELECT), self.height())

    def mousePressEvent(self, event):
        index = self.logicalIndexAt(event.position().toPoint())
        section = QRect(self.sectionViewportPosition(index), 0, self.sectionSize(index), self.height())
        if index == SELECT and self.check_rect(section).contains(event.position().toPoint()):
            self.select_all_changed.emit(self.state != Qt.CheckState.Checked)
            event.accept()
            return
        super().mousePressEvent(event)


def show_results(parent, adapter, results):
    dialog = QDialog(parent)
    dialog.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
    dialog.setWindowTitle("Wynik porównania")
    dialog.resize(870, 440)
    dialog.results = results
    dialog.adapter = adapter
    layout = QVBoxLayout(dialog)
    headers = [adapter.reference_label, adapter.description_label]
    with_participant = any(key == "participant" for key, _ in adapter.extra_columns)
    if with_participant:
        headers.append("Uczestnik")
    headers.extend(("Kwota ze zrzutu", "Kwota w ewidencji", "Wynik"))
    table = QTableWidget(len(results), len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setAlternatingRowColors(True)
    table.verticalHeader().hide()
    table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
    status_column = len(headers) - 1
    for col, width in ((0, 115), (status_column - 2, 125), (status_column - 1, 125), (status_column, 155)):
        table.setColumnWidth(col, width)
    if with_participant:
        table.setColumnWidth(2, 145)
    for index, (status, ref, label, captured, current, participant) in enumerate(results):
        amounts = (format_amount(captured) if captured is not None else "—",
                   format_amount(current) if current is not None else "—")
        person = (participant,) if with_participant else ()
        for column, value in enumerate((ref, label, *person, *amounts, status)):
            item = readonly(value)
            if column == status_column:
                tint(item, status)
            if column in (status_column - 2, status_column - 1):
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            table.setItem(index, column, item)
    layout.addWidget(table)
    close = QDialogButtonBox()
    excel = close.addButton("Raport Excel", QDialogButtonBox.ButtonRole.ActionRole)
    pdf = close.addButton("Raport PDF", QDialogButtonBox.ButtonRole.ActionRole)
    excel.clicked.connect(lambda: export_comparison(dialog, "xlsx"))
    pdf.clicked.connect(lambda: export_comparison(dialog, "pdf"))
    close_button = close.addButton("Zamknij", QDialogButtonBox.ButtonRole.RejectRole)
    close_button.clicked.connect(dialog.reject)
    layout.addWidget(close)
    dialog.exec()
    dialog.deleteLater()


def comparison_report(adapter, results):
    headers = [adapter.reference_label, adapter.description_label]
    with_participant = any(key == "participant" for key, _ in adapter.extra_columns)
    if with_participant:
        headers.append("Uczestnik")
    headers.extend(("Kwota ze zrzutu", "Kwota w ewidencji", "Wynik"))
    columns = tuple(ReportColumn(label, 29 if i == 1 else 19, i in (
        len(headers) - 3, len(headers) - 2
    )) for i, label in enumerate(headers))
    rows = []
    for status, reference, label, captured, current, participant in results:
        values = [reference, label]
        if with_participant:
            values.append(participant)
        values.extend((captured, current, status))
        rows.append(tuple(values))
    statuses = [result[0] for result in results]
    captured_total = sum(result[3] or 0 for result in results)
    current_total = sum(result[4] or 0 for result in results)
    counts = (
        ("Liczba wszystkich pozycji", len(results) * 100),
        ("Pozycje zgodne", statuses.count("Zgodna") * 100),
        ("Pozycje z rozbieżnościami", statuses.count("Różnica kwotowa") * 100),
        ("Wyłącznie w ewidencji", statuses.count("Tylko w ewidencji") * 100),
        ("Wyłącznie na zrzucie", sum(status in ("Niedopasowana", "Potencjalny duplikat")
                                     for status in statuses) * 100),
        ("Łączna kwota ze zrzutu", captured_total),
        ("Łączna kwota w ewidencji", current_total),
        ("Różnica kwot", captured_total - current_total),
    )
    metadata = (
        ("Zakładka", adapter.tab_name), ("Źródło finansowania", adapter.source_name),
        ("Rok", adapter.year),
    )
    return TableReport("Raport z porównania danych", metadata, columns, tuple(rows), (), counts)


def export_comparison(dialog, extension):
    stamp = datetime.now().astimezone()
    safe_tab = "".join(char if char.isalnum() or char in "-_" else "-" for char in
                       dialog.adapter.tab_name).strip("-_") or "raport"
    name = f"raport-{safe_tab}-{stamp:%Y-%m-%d-%H%M%S}"
    report = comparison_report(dialog.adapter, dialog.results)
    return export_report_file(dialog, report, extension, name)


class ScreenshotPreview(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.images = []
        layout = QVBoxLayout(self)
        selector = QHBoxLayout()
        self.image_selector = QComboBox()
        self.image_selector.currentIndexChanged.connect(self.update_preview)
        selector.addWidget(self.image_selector, 1)
        self.full_size = QCheckBox("100%")
        self.full_size.toggled.connect(self.update_preview)
        selector.addWidget(self.full_size)
        layout.addLayout(selector)
        self.scroller = QScrollArea()
        self.scroller.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label = QLabel()
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroller.setWidget(self.image_label)
        self.scroller.viewport().installEventFilter(self)
        layout.addWidget(self.scroller, 1)

    def add_image(self, image):
        self.images.append(image)
        number = len(self.images)
        self.image_selector.addItem(f"Zrzut {number}")
        self.show_image(number)
        return number

    def show_image(self, number):
        self.image_selector.setCurrentIndex(number - 1)

    def eventFilter(self, watched, event):
        if watched is self.scroller.viewport() and event.type() == QEvent.Type.Resize:
            self.update_preview()
        return super().eventFilter(watched, event)

    def update_preview(self):
        index = self.image_selector.currentIndex()
        if not 0 <= index < len(self.images):
            return
        pixmap = QPixmap.fromImage(self.images[index])
        if not self.full_size.isChecked():
            pixmap = pixmap.scaled(self.scroller.viewport().size(), Qt.AspectRatioMode.KeepAspectRatio,
                                   Qt.TransformationMode.SmoothTransformation)
        self.image_label.setPixmap(pixmap)
        self.image_label.resize(pixmap.size())


class CaptureDialog(QDialog):
    def __init__(self, parent, adapter, *, compare):
        super().__init__(parent)
        self.adapter = adapter
        self.compare = compare
        self.pending = False
        self.records = []
        self.worker = None
        self.incomplete_signature = None
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.setWindowTitle("Porównaj dane ze zrzutów" if compare else "Wklej dane ze zrzutu")
        self.resize(1110, 610)
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.add_image = QPushButton("Dodaj zrzut ze schowka")
        self.add_image.clicked.connect(self.read_clipboard)
        controls.addWidget(self.add_image)
        self.target = QComboBox()
        for label, key in adapter.targets:
            self.target.addItem(label, key)
        controls.addWidget(self.target, 1)
        self.target.currentIndexChanged.connect(self.reload_records)
        add = QPushButton("Dodaj wiersz")
        add.clicked.connect(lambda: self.append_rows([RecognizedRow("", "", "", "")], 0))
        controls.addWidget(add)
        layout.addLayout(controls)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.preview = ScreenshotPreview()
        splitter.addWidget(self.preview)

        self.status_column = EXTRA_START + len(adapter.extra_columns)
        self.table = QTableWidget(0, self.status_column + 1)
        self.table.setHorizontalHeaderLabels(("Zaznacz", "Wykryte dane OCR", adapter.reference_label,
                                              adapter.description_label, "Kwota (zł)",
                                              *(label for _, label in adapter.extra_columns), "Sprawdzenie"))
        self.table.horizontalHeaderItem(SELECT).setText("")
        self.selection_header = SelectionHeader(self.table)
        self.table.setHorizontalHeader(self.selection_header)
        self.selection_header.select_all_changed.connect(self.select_all)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(LABEL, QHeaderView.ResizeMode.Stretch)
        for column, width in ((SELECT, 124), (SOURCE, 210), (REFERENCE, 109), (AMOUNT, 96), (self.status_column, 142)):
            self.table.setColumnWidth(column, width)
        self.table.itemChanged.connect(self.update_statuses)
        self.table.itemChanged.connect(self.reset_incomplete_confirmation)
        self.table.cellClicked.connect(self.select_source)
        splitter.addWidget(self.table)
        splitter.setSizes([325, 785])
        layout.addWidget(splitter, 1)
        self.message = QLabel()
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setObjectName("budgetMessage")
        self.message.setWordWrap(True)
        self.message.hide()
        layout.addWidget(self.message)
        hint = QLabel("Popraw pola w tabeli i zaznacz wiersze do porównania." if compare else
                      "Popraw pola i zaznacz wiersze do zapisania. Sprawdź każdy potencjalny duplikat.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.confirm = buttons.addButton("Porównaj" if compare else "Zapisz zaznaczone",
                                         QDialogButtonBox.ButtonRole.AcceptRole)
        self.confirm.clicked.connect(self.process)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Zamknij" if compare else "Anuluj")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.reload_records()

    def notify(self, message):
        self.message.setText(message)
        self.message.setVisible(bool(message))

    def read_clipboard(self):
        if self.pending:
            return
        image = QApplication.clipboard().image()
        if image.isNull():
            self.notify("Schowek nie zawiera obrazu. Skopiuj zrzut ekranu i spróbuj ponownie.")
            return
        self.preview.add_image(image)
        self.pending = True
        self.add_image.setEnabled(False)
        self.confirm.setEnabled(False)
        self.notify("Trwa lokalne rozpoznawanie tekstu…")
        self.worker = OcrWorker(image, self.adapter.parser)
        self.worker.signals.done.connect(self.recognition_finished, Qt.ConnectionType.QueuedConnection)
        QThreadPool.globalInstance().start(self.worker)

    def recognition_finished(self, rows, error):
        self.pending = False
        self.worker = None
        self.add_image.setEnabled(True)
        self.append_rows(rows or [], len(self.preview.images))
        self.notify(error)

    def select_source(self, row, column):
        image_number = self.table.item(row, SOURCE).data(Qt.ItemDataRole.UserRole)
        if image_number:
            self.preview.show_image(image_number)

    def append_rows(self, rows, image_number):
        with QSignalBlocker(self.table):
            for capture in rows:
                row = self.table.rowCount()
                self.table.insertRow(row)
                select = readonly("")
                select.setFlags(select.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                select.setCheckState(Qt.CheckState.Unchecked)
                self.table.setItem(row, SELECT, select)
                source = readonly(capture.text)
                source.setToolTip(capture.text)
                source.setData(Qt.ItemDataRole.UserRole, image_number)
                self.table.setItem(row, SOURCE, source)
                extra = dict(capture.extra)
                fields = [(REFERENCE, "reference", capture.reference), (LABEL, "label", capture.label),
                          (AMOUNT, "amount", capture.amount)]
                fields.extend((column, key, extra.get(key, ""))
                              for column, (key, _) in enumerate(self.adapter.extra_columns, EXTRA_START))
                for col, key, value in fields:
                    item = QTableWidgetItem(value)
                    if col == AMOUNT:
                        item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                    if key in capture.review:
                        item.setData(REVIEW_ROLE, True)
                        tint(item, "Potencjalny duplikat")
                        item.setToolTip("Sprawdź przypisanie do kolumny.")
                    if key in capture.review or (col in (REFERENCE, LABEL, AMOUNT) and not value.strip()):
                        self.highlight_incomplete(item, capture.text)
                    self.table.setItem(row, col, item)
                if self.compare and capture.amount and (capture.reference or capture.label):
                    select.setCheckState(Qt.CheckState.Checked)
        self.update_statuses()

    def highlight_incomplete(self, item, source):
        item.setBackground(QBrush(QColor("#51422e")))
        item.setForeground(QBrush(QColor("#ffe4a8")))
        item.setToolTip(f"Sprawdź rozpoznanie. Wykryte dane OCR: {source}")

    def select_all(self, checked):
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        with QSignalBlocker(self.table):
            for row in range(self.table.rowCount()):
                self.table.item(row, SELECT).setCheckState(state)
        self.selection_header.update_state(
            self.table.rowCount(), self.table.rowCount() if checked else 0
        )

    def update_selection_header(self):
        selected = sum(self.table.item(row, SELECT).checkState() == Qt.CheckState.Checked
                       for row in range(self.table.rowCount()))
        self.selection_header.update_state(self.table.rowCount(), selected)

    def incomplete_rows(self, selected):
        incomplete = []
        for row in selected:
            missing = []
            if not self.table.item(row, REFERENCE).text().strip() and not self.table.item(row, LABEL).text().strip():
                missing.append(REFERENCE)
                missing.append(LABEL)
            if not self.table.item(row, AMOUNT).text().strip():
                missing.append(AMOUNT)
            for column, (key, _) in enumerate(self.adapter.extra_columns, EXTRA_START):
                if key == "participant" and not self.table.item(row, column).text().strip():
                    missing.append(column)
            missing.extend(column for column in range(REFERENCE, self.status_column)
                           if self.table.item(row, column).data(REVIEW_ROLE))
            if self.table.item(row, SOURCE).toolTip() and any(
                    word in self.table.item(row, SOURCE).toolTip().casefold()
                    for word in ("niepełn", "weryfik")):
                missing.extend((REFERENCE, LABEL))
            if missing:
                incomplete.append((row, set(missing)))
        return incomplete

    def confirm_incomplete(self, selected):
        incomplete = self.incomplete_rows(selected)
        if not incomplete:
            self.incomplete_signature = None
            return True
        for row, columns in incomplete:
            for column in columns:
                self.highlight_incomplete(self.table.item(row, column),
                                          self.table.item(row, SOURCE).text())
            for column in range(1, self.status_column):
                if column not in columns:
                    self.highlight_incomplete(self.table.item(row, column),
                                              self.table.item(row, SOURCE).text())
        signature = tuple(
            (row, tuple(self.table.item(row, column).text() for column in range(self.table.columnCount()
                                                                               - 1)),
             self.table.item(row, SELECT).checkState().value)
            for row, _ in incomplete
        )
        self.notify(
            "Niektóre zaznaczone pozycje zawierają niepełne dane. Sprawdź poprawność "
            "rozpoznanych informacji. Jeżeli mimo to chcesz kontynuować, ponownie kliknij "
            "przycisk zapisu." if not self.compare else
            "Niektóre zaznaczone pozycje zawierają niepełne dane. Sprawdź rozpoznane informacje. "
            "Jeżeli mimo to chcesz kontynuować, ponownie kliknij przycisk Porównaj."
        )
        first_confirmation = signature != self.incomplete_signature
        self.incomplete_signature = signature
        if first_confirmation:
            QMessageBox.warning(self, "Dane wymagają weryfikacji", self.message.text())
            return False
        return True

    def value_at(self, row):
        reference, label, amount = (self.table.item(row, col).text().strip() for col in (REFERENCE, LABEL, AMOUNT))
        if any(char in reference + label for char in "\n\r\t"):
            raise ValueError("Identyfikator i opis muszą mieścić się w jednym wierszu.")
        if "," not in amount and amount.count(".") == 1:
            amount = amount.replace(".", ",")
        extra = tuple((key, self.table.item(row, column).text().strip())
                      for column, (key, _) in enumerate(self.adapter.extra_columns, EXTRA_START)
                      if self.table.item(row, column).text().strip())
        extra = (*extra, ("source_text", self.table.item(row, SOURCE).text().strip()))
        return CaptureValue(reference, label, parse_amount(amount) if amount else None, extra)

    def reload_records(self):
        try:
            self.records = self.adapter.load(self.target.currentData())
        except (OSError, sqlite3.Error) as error:
            self.records = []
            self.notify(str(error))
        self.update_statuses()

    def update_statuses(self):
        candidates = []
        for row in range(self.table.rowCount()):
            try:
                candidates.append(self.value_at(row))
            except ValueError:
                candidates.append(None)
        counts = Counter(value.pair for value in candidates if value is not None)
        with QSignalBlocker(self.table):
            for index, value in enumerate(candidates):
                label = "Uzupełnij pola"
                if value is not None:
                    record, ambiguous = resolve(value, self.records)
                    if ambiguous or counts[value.pair] > 1 or (record is not None and not self.compare):
                        label = "Potencjalny duplikat"
                    elif record is not None:
                        label = "Zgodna" if record.amount == value.amount else "Różnica kwotowa"
                    else:
                        label = "Niedopasowana" if self.compare else "Nowa pozycja"
                status = readonly(label)
                tint(status, label)
                if value is None:
                    self.highlight_incomplete(status, self.table.item(index, SOURCE).text())
                self.table.setItem(index, self.status_column, status)
        self.confirm.setEnabled(not self.pending and bool(candidates))
        self.update_selection_header()

    def reset_incomplete_confirmation(self, item):
        if item.column() != SELECT:
            self.incomplete_signature = None
            if item.data(REVIEW_ROLE):
                item.setData(REVIEW_ROLE, None)
                item.setToolTip("")
                item.setBackground(QBrush())
                item.setForeground(QBrush())

    def process(self):
        if self.pending:
            return
        try:
            selected = [row for row in range(self.table.rowCount())
                        if self.table.item(row, SELECT).checkState() == Qt.CheckState.Checked]
            if not self.confirm_incomplete(selected):
                return
            values = [self.value_at(row) for row in selected]
            if not values:
                raise ValueError("Zaznacz co najmniej jeden sprawdzony wiersz.")
            key = self.target.currentData()
            records = self.adapter.load(key)
            if self.compare:
                show_results(self, self.adapter, compare_rows(values, records))
            else:
                edits = import_rows(values, records)
                added = sum(record is None for record, _ in edits)
                self.adapter.save(key, edits)
                QMessageBox.information(self, "Zapisano dane", f"Zapisano pozycji: {added}.")
                self.accept()
        except (OSError, sqlite3.Error, ValueError) as error:
            self.notify(str(error))


def capture_from_clipboard(parent, adapter, *, compare):
    dialog = CaptureDialog(parent, adapter, compare=compare)
    dialog.read_clipboard()
    dialog.exec()
    dialog.deleteLater()
