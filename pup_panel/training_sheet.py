"""Arkusz szczegółowy Szkolenia – faktury."""

from datetime import date, datetime, timedelta
import re
import sqlite3
import json

from PySide6.QtCore import QDate, QEvent, QLineF, QRectF, QSortFilterProxyModel, QTimer, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QCalendarWidget, QComboBox, QDialog, QDialogButtonBox, QHeaderView, QMessageBox,
    QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QSpinBox, QStyleOptionViewItem, QVBoxLayout, QWidget,
)

from .funds_grid import (
    ALIGN_RIGHT, DISPLAY, EDIT, FundsDelegate, FundsTable, SheetModel, parse_amount,
)
from .report_export import ReportColumn, format_amount
from .term_picker import TermPicker

COLUMNS = ("Lp.", "Nr umowy", "Kwota", "Nazwa szkolenia", "Termin szkolenia",
           "Uczestnik", "Planowana data zapłaty", "Zapłacono")
NUMBER, CONTRACT, AMOUNT, TITLE, TERM, PARTICIPANT, PAYMENT_DATE, PAID = range(len(COLUMNS))
FIELDS = {
    CONTRACT: "contract", AMOUNT: "amount_grosze", TITLE: "title", PARTICIPANT: "participant",
    PAYMENT_DATE: "planned_payment_date", PAID: "paid",
}
CHECK = Qt.ItemDataRole.CheckStateRole
TERM_HINT = "Wpisz okres w formacie DD.MM.RRRR – DD.MM.RRRR."


def payment_status(row, days):
    if row["paid"]:
        return "paid"
    raw = row["planned_payment_date"]
    if not raw:
        return "no-date"
    due = date.fromisoformat(raw)
    today = date.today()
    if due < today:
        return "overdue"
    if due <= today + timedelta(days=days):
        return "upcoming"
    return "normal"


def parse_payment_date(text):
    raw = text.strip()
    if not raw:
        return None
    for pattern in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, pattern).date().isoformat()
        except ValueError:
            pass
    raise ValueError("Wpisz planowaną datę zapłaty w formacie DD.MM.RRRR.")


class DatePicker(QDialog):
    def __init__(self, parent, value, *, title="Planowana data zapłaty"):
        super().__init__(parent)
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)
        self.editor = QLineEdit()
        self.editor.setPlaceholderText("DD.MM.RRRR")
        self.editor.setText(date.fromisoformat(value).strftime("%d.%m.%Y") if value else "")
        layout.addWidget(self.editor)
        self.calendar = QCalendarWidget()
        self.calendar.setSelectedDate(QDate.currentDate() if not value else QDate.fromString(value, "yyyy-MM-dd"))
        self.calendar.clicked.connect(lambda qdate: self.editor.setText(qdate.toString("dd.MM.yyyy")))
        layout.addWidget(self.calendar)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Zatwierdź")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        buttons.addButton("Wyczyść", QDialogButtonBox.ButtonRole.ResetRole).clicked.connect(self.editor.clear)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def accept(self):
        try:
            self.value = parse_payment_date(self.editor.text())
        except ValueError as error:
            self.editor.setToolTip(str(error))
            return
        super().accept()


class TrainingFilters(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.filters = {}

    def filterAcceptsRow(self, source_row, source_parent):
        model = self.sourceModel()
        row = model.task(source_row)
        if row is None:
            return True
        for column, criteria in self.filters.items():
            if "text" in criteria:
                value = str(model.data(model.index(source_row, column), DISPLAY) or "").casefold()
                if criteria["text"].casefold() not in value:
                    return False
            if "min" in criteria or "max" in criteria:
                lower, upper = criteria.get("min"), criteria.get("max")
                if column == AMOUNT:
                    value = row["amount_grosze"]
                    if lower is not None and value < lower or upper is not None and value > upper: return False
                elif column == TERM:
                    start = date.fromisoformat(row["starts_on"]) if row["starts_on"] else None
                    end = date.fromisoformat(row["ends_on"]) if row["ends_on"] else None
                    if start is None or end is None or lower is not None and end < lower or upper is not None and start > upper: return False
                else:
                    value = date.fromisoformat(row["planned_payment_date"]) if row["planned_payment_date"] else None
                    if value is None or lower is not None and value < lower or upper is not None and value > upper: return False
            if "paid" in criteria and bool(row["paid"]) != criteria["paid"]:
                return False
        return True

    def set_filter(self, column, criteria):
        if criteria:
            self.filters[column] = criteria
        else:
            self.filters.pop(column, None)
        self.invalidateFilter()


class FilterHeader(QHeaderView):
    """Wspólny nagłówek arkuszy z polami przewijanymi razem z kolumnami."""

    def __init__(self, orientation, table):
        super().__init__(orientation, table)
        self.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
        self.setFixedHeight(80)
        self.setDefaultAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter)
        self.setStyleSheet("QHeaderView::section { padding:5px 6px 40px 6px; }")
        self.setMinimumSectionSize(50)
        self.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.setSectionsMovable(False)
        self.setStretchLastSection(False)
        self.filter_bar = QWidget(self)
        self.filter_bar.setFixedHeight(38)
        self.filter_bar.setStyleSheet("background:#151F2E;")
        self.filter_widgets = []
        self.sectionResized.connect(self.layout_filters)
        self.geometriesChanged.connect(self.layout_filters)
        table.horizontalScrollBar().valueChanged.connect(self.layout_filters)

    def add_filter(self, editor):
        cell = QWidget(self.filter_bar)
        layout = QHBoxLayout(cell)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(2)
        editor.setMinimumWidth(0)
        layout.addWidget(editor)
        self.filter_widgets.append((cell, editor))

    def layout_filters(self, *_):
        height = self.filter_bar.height()
        self.filter_bar.setGeometry(0, self.height() - height, self.width(), height)
        for column, (cell, _) in enumerate(self.filter_widgets):
            cell.setGeometry(self.sectionViewportPosition(column), 0, self.sectionSize(column), height)
        self.filter_bar.raise_()


def parse_term(text):
    if not text:
        return None, None
    pattern = r"([0-9]{2}\.[0-9]{2}\.[0-9]{4}|[0-9]{4}-[0-9]{2}-[0-9]{2})"
    match = re.fullmatch(rf"{pattern}\s*(?:–|—|-|\bdo\b)\s*{pattern}", text)
    if not match:
        raise ValueError(TERM_HINT)
    dates = []
    for value in match.groups():
        if "." in value:
            day, month, year = value.split(".")
            value = f"{year}-{month}-{day}"
        try:
            dates.append(date.fromisoformat(value))
        except ValueError as error:
            raise ValueError("Termin zawiera nieprawidłową datę.") from error
    start, end = dates
    if end < start:
        raise ValueError("Zakończenie szkolenia nie może poprzedzać rozpoczęcia.")
    return start.isoformat(), end.isoformat()


def format_term(row):
    if not row["starts_on"]:
        return ""
    start = date.fromisoformat(row["starts_on"])
    end = date.fromisoformat(row["ends_on"])
    return f"{start:%d.%m.%Y} – {end:%d.%m.%Y}"


def parse_paid(text):
    value = text.casefold()
    if value in ("tak", "true", "1", "x", "✓"):
        return 1
    if value in ("nie", "false", "0", ""):
        return 0
    raise ValueError("W kolumnie Zapłacono wpisz Tak albo Nie.")


class TrainingModel(SheetModel):
    columns = COLUMNS
    has_total = False
    totals_changed = Signal()

    warning_days = 3

    def recalculate(self):
        self.total_amount = sum(row["amount_grosze"] for row in self.rows)
        self.total_paid = sum(row["amount_grosze"] for row in self.rows if row["paid"])
        self.totals_changed.emit()

    def flags(self, index):
        flags = super().flags(index)
        if not index.isValid() or index.column() == NUMBER:
            return flags
        if index.column() == PAID:
            return flags | Qt.ItemFlag.ItemIsUserCheckable
        return flags | Qt.ItemFlag.ItemIsEditable

    def data(self, index, role=DISPLAY):
        if not index.isValid():
            return None
        row, column = index.row(), index.column()
        kind = self.pinned_rank(row)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if column == AMOUNT:
                return ALIGN_RIGHT
            if column in (NUMBER, PAID):
                return Qt.AlignmentFlag.AlignCenter
        if role == Qt.ItemDataRole.BackgroundRole and index.row() < len(self.rows):
            state = payment_status(self.rows[index.row()], self.warning_days)
            color = {"upcoming": "#59472d", "overdue": "#58383d"}.get(state)
            return QBrush(QColor(color)) if color else None
        if role == Qt.ItemDataRole.ToolTipRole:
            if column == TERM:
                return TERM_HINT
            if not kind and column in (CONTRACT, TITLE, PARTICIPANT):
                return self.rows[row][FIELDS[column]]
        entry = self.task(row)
        if column == PAID:
            paid = entry is not None and entry["paid"]
            if role == CHECK:
                return Qt.CheckState.Checked if paid else Qt.CheckState.Unchecked
            if role in (DISPLAY, EDIT):
                return "Tak" if paid else "Nie"
        if entry is None or role not in (DISPLAY, EDIT):
            return None
        if column == NUMBER:
            return row + 1
        if column == AMOUNT:
            return format_amount(entry["amount_grosze"])
        if column == TERM:
            return format_term(entry)
        if column == PAYMENT_DATE:
            return date.fromisoformat(entry["planned_payment_date"]).strftime("%d.%m.%Y") if entry["planned_payment_date"] else ""
        return entry[FIELDS[column]]

    def sort_key(self, row, column):
        entry = self.rows[row]
        if column == NUMBER:
            return row
        if column == TERM:
            return (entry["starts_on"] or "", entry["ends_on"] or "")
        if column == PAYMENT_DATE:
            return entry["planned_payment_date"] or ""
        value = entry[FIELDS[column]]
        return value.casefold() if isinstance(value, str) else value

    def setData(self, index, value, role=EDIT):
        if role == CHECK and self.flags(index) & Qt.ItemFlag.ItemIsUserCheckable:
            checked = value == Qt.CheckState.Checked or value == Qt.CheckState.Checked.value
            return self.apply_cells({index.row(): {PAID: "Tak" if checked else "Nie"}})
        if role == EDIT and self.flags(index) & Qt.ItemFlag.ItemIsEditable:
            return self.apply_cells({index.row(): {index.column(): value}})
        return False

    def apply_cells(self, cells):
        edits = []
        try:
            for index, values in sorted(cells.items()):
                entry = self.task(index)
                changes = self.validate_cells(index, values)
                explicit_amount = bool(str(values.get(AMOUNT, "")).strip())
                if changes and (entry is not None or any(changes.values()) or explicit_amount):
                    edits.append((entry["id"] if entry is not None else None, changes))
            if edits:
                self.update_rows(self.save(edits))
        except (ValueError, sqlite3.Error, OSError) as error:
            self.message.emit(str(error))
            return False
        self.finish_edit()
        return True

    def validate_cells(self, row, values):
        changes = {}
        for column, value in values.items():
            value = str(value).strip()
            if column == NUMBER:
                # Numer z kopiowanego zakresu zastępuje automatyczna numeracja.
                continue
            if column == TERM:
                changes["starts_on"], changes["ends_on"] = parse_term(value)
            elif column == PAYMENT_DATE:
                changes["planned_payment_date"] = parse_payment_date(value)
            elif column == AMOUNT:
                changes["amount_grosze"] = parse_amount(value) if value else 0
            elif column == PAID:
                changes["paid"] = parse_paid(value)
            else:
                changes[FIELDS[column]] = value
        return changes


class CenteredCheckboxCells:
    checkbox_columns = ()

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index.column() in self.checkbox_columns:
            option.features &= ~QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator
            option.text = ""

    def check_rect(self, rect):
        center = rect.center()
        return QRectF(center.x() - 7, center.y() - 7, 14, 14)

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        state = index.data(CHECK) if index.column() in self.checkbox_columns else None
        if state is None:
            return
        painter.save()
        rect = self.check_rect(option.rect)
        checked = state in (Qt.CheckState.Checked, Qt.CheckState.Checked.value)
        painter.setPen(QPen(QColor("#9BAEC3"), 1))
        painter.setBrush(QColor("#3984DD" if checked else "#111A28"))
        painter.drawRoundedRect(rect, 2, 2)
        if checked:
            painter.setPen(QPen(QColor("#E8EEF5"), 1.6))
            painter.drawLine(QLineF(rect.x() + 3, rect.y() + 7, rect.x() + 6, rect.y() + 10))
            painter.drawLine(QLineF(rect.x() + 6, rect.y() + 10, rect.x() + 11, rect.y() + 4))
        painter.restore()

    def editorEvent(self, event, model, option, index):
        if index.column() not in self.checkbox_columns or not index.flags() & Qt.ItemFlag.ItemIsUserCheckable:
            return super().editorEvent(event, model, option, index)
        mouse = event.type() in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                                 QEvent.Type.MouseButtonDblClick)
        if mouse and event.button() == Qt.MouseButton.LeftButton:
            if not self.check_rect(option.rect).adjusted(-3, -3, 3, 3).contains(event.position()):
                return False
            if event.type() != QEvent.Type.MouseButtonRelease:
                return True
        elif event.type() != QEvent.Type.KeyPress or event.key() != Qt.Key.Key_Space:
            return False
        state = index.data(CHECK)
        checked = state in (Qt.CheckState.Checked, Qt.CheckState.Checked.value)
        next_state = Qt.CheckState.Unchecked if checked else Qt.CheckState.Checked
        return model.setData(index, next_state, CHECK)


class TrainingDelegate(CenteredCheckboxCells, FundsDelegate):
    checkbox_columns = (PAID,)

    def createEditor(self, parent, option, index):
        if index.column() == TERM:
            return None
        return super().createEditor(parent, option, index)


class TrainingTable(FundsTable):
    term_requested = Signal(object)
    delete_requested = Signal(object)
    geometry_changed = Signal()

    def adjust_filter_viewport(self):
        # Kept as a layout hook: filters are hosted inside the header now, so
        # QTableView's viewport naturally starts below them.
        header = self.horizontalHeader()
        if header is not None and hasattr(header, "filter_bar"):
            header.filter_bar.setGeometry(0, header.height() - header.filter_bar.height(),
                                          header.width(), header.filter_bar.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self.geometry_changed.emit)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Delete:
            indexes = self.selectionModel().selectedIndexes()
            if not indexes and self.currentIndex().isValid():
                indexes = [self.currentIndex()]
            rows = set()
            for index in indexes:
                source = self.model().mapToSource(index)
                entry = self.model().sourceModel().task(source.row())
                if entry is not None:
                    rows.add(entry["id"])
            if rows:
                self.delete_requested.emit(sorted(rows))
                event.accept()
                return
        index = self.currentIndex()
        if index.column() in (TERM, PAYMENT_DATE) and event.key() in (Qt.Key.Key_F2, Qt.Key.Key_Enter, Qt.Key.Key_Return):
            self.term_requested.emit(index)
            return
        super().keyPressEvent(event)


def summary_cards(captions):
    cards = QHBoxLayout()
    figures = []
    for caption in captions:
        card = QWidget()
        card.setObjectName("trainingSummary")
        card.setStyleSheet("QWidget#trainingSummary {background:#151F2E;border:1px solid #29394D;border-radius:8px;}")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(12, 6, 12, 6)
        label = QLabel(caption)
        label.setStyleSheet("color:#9BAEC3;")
        amount = QLabel()
        amount.setStyleSheet("font-size:17px;font-weight:600;")
        card_layout.addWidget(label)
        card_layout.addWidget(amount)
        cards.addWidget(card, 1)
        figures.append(amount)
    return cards, figures


class TrainingSheet(QWidget):
    data_saved = Signal()

    def __init__(self, task, store):
        super().__init__()
        self.limit = task["limit_grosze"]
        self.store = store
        self.task_id = task["id"]
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        cards, self.figures = summary_cards(("Limit", "Zaangażowanie", "Zapłacono"))
        layout.addLayout(cards)

        filter_row = QHBoxLayout()
        self.clear_filters_button = QPushButton("Wyczyść filtry")
        self.reset_widths_button = QPushButton("Domyślne szerokości")
        filter_row.addWidget(self.clear_filters_button)
        filter_row.addWidget(self.reset_widths_button)
        filter_row.addWidget(QLabel("Ostrzegaj przed terminem płatności"))
        self.warning_days = QSpinBox(); self.warning_days.setRange(0, 30); self.warning_days.setSuffix(" dni")
        self.warning_days.setValue(int(store.setting("payment_warning_days", "3")))
        filter_row.addWidget(self.warning_days)
        self.visible_count = QLabel("Pozycje pasujące do filtrów: 0 z 0")
        self.visible_count.setStyleSheet("color:#9BAEC3;")
        filter_row.addStretch()
        filter_row.addWidget(self.visible_count)
        layout.addLayout(filter_row)
        self.model = TrainingModel(self.save, self)
        self.model.warning_days = self.warning_days.value()
        self.proxy = TrainingFilters(self)
        self.proxy.setSourceModel(self.model)
        self.warning_days.valueChanged.connect(self.set_warning_days)
        self.clear_filters_button.clicked.connect(self.clear_filters)
        self.reset_widths_button.clicked.connect(self.reset_column_widths)
        self.proxy.rowsInserted.connect(lambda *_: self.update_visible_count())
        self.proxy.rowsRemoved.connect(lambda *_: self.update_visible_count())
        self.proxy.modelReset.connect(self.update_visible_count)
        self.day_timer = QTimer(self); self.day_timer.setInterval(60_000)
        self.day_timer.timeout.connect(self.refresh_payment_states); self.day_timer.start()
        self.table = TrainingTable()
        self.table.setModel(self.proxy)
        self.table.setItemDelegate(TrainingDelegate(self.table))
        self.table.clicked.connect(self.open_term)
        self.table.term_requested.connect(self.open_term)
        self.table.delete_requested.connect(self.delete_entries)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.open_row_menu)
        self.table.setAccessibleName("Arkusz Szkolenia – faktury")
        self.table.setFont(QFont("Segoe UI", 10))
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                   | QAbstractItemView.EditTrigger.EditKeyPressed
                                   | QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(36)
        for column, width in enumerate((53, 113, 100, 177, 174, 148, 148, 88)):
            self.table.setColumnWidth(column, width)
        header = FilterHeader(Qt.Orientation.Horizontal, self.table)
        self.table.setHorizontalHeader(header)
        self.filter_header = header
        width_key = f"table_widths_{task.get('template_number', 1)}"
        self.width_key = width_key
        try:
            stored_widths = json.loads(store.setting(width_key, "[]"))
        except (TypeError, ValueError):
            stored_widths = []
        initial_widths = (50, 140, 120, 400, 230, 200, 180, 110)
        for column, width in enumerate(initial_widths):
            header.resizeSection(column, max(40, stored_widths[column]) if column < len(stored_widths) else width)
        header.sectionResized.connect(lambda *_: self.save_column_widths(width_key))
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.filter_bar = header.filter_bar
        self.filter_widgets = header.filter_widgets
        self.filter_criteria = {}
        for column in range(len(COLUMNS)):
            if column == PAID:
                widget = QComboBox(); widget.addItems(("Wszystkie", "Tak", "Nie"))
                widget.currentTextChanged.connect(lambda value, col=column: self.apply_inline_filter(col, value))
            else:
                widget = QLineEdit(); widget.setClearButtonEnabled(True)
                widget.setPlaceholderText("Od – do" if column in (AMOUNT, TERM, PAYMENT_DATE) else "Filtruj")
                widget.textChanged.connect(lambda value, col=column: self.apply_inline_filter(col, value))
            header.add_filter(widget)
        self.table.geometry_changed.connect(self.layout_filter_row)
        self.layout_filter_row()
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(NUMBER, Qt.SortOrder.AscendingOrder)
        layout.addWidget(self.table, 1)
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setObjectName("budgetMessage")
        self.status.setWordWrap(True)
        self.status.hide()
        layout.addWidget(self.status)
        hint = QLabel("Nową pozycję wpisz w pustym wierszu. Kliknij datę zapłaty lub termin szkolenia, aby otworzyć kalendarz.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#9BAEC3;")
        layout.addWidget(hint)
        self.model.message.connect(self.show_message)
        self.model.totals_changed.connect(self.show_totals)
        try:
            self.model.load(store.training_rows(self.task_id))
            self.update_visible_count()
            QTimer.singleShot(0, self.scroll_to_first_record)
        except (OSError, sqlite3.Error) as error:
            self.show_message(str(error))

    def show_totals(self):
        totals = self.store.training_totals(self.task_id)
        for label, amount in zip(self.figures, (self.limit, totals["engaged_grosze"], totals["paid_grosze"])):
            label.setText(f"{format_amount(amount)} zł")

    def save(self, edits):
        rows = self.store.apply_training_edits(self.task_id, edits)
        self.data_saved.emit()
        return rows

    def showEvent(self, event):
        super().showEvent(event)
        self.layout_filter_row()
        QTimer.singleShot(0, self.scroll_to_first_record)
        # The detail page is inserted into the stack while its transition effect is starting.
        # Repeat after the layout settles so Qt cannot restore the first row above the viewport.
        QTimer.singleShot(240, self.refresh_initial_table_position)

    def refresh_initial_table_position(self):
        self.layout_filter_row()
        self.scroll_to_first_record()

    def open_term(self, index):
        if index.column() == PAYMENT_DATE:
            source_index = self.proxy.mapToSource(index)
            row = self.model.task(source_index.row())
            dialog = DatePicker(self, row["planned_payment_date"] if row else None)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                display = date.fromisoformat(dialog.value).strftime("%d.%m.%Y") if dialog.value else ""
                self.proxy.setData(index, display, EDIT)
            dialog.deleteLater()
            return
        if index.column() != TERM or not index.flags() & Qt.ItemFlag.ItemIsEditable:
            return
        row = self.model.task(self.proxy.mapToSource(index).row())
        dates = (row["starts_on"], row["ends_on"]) if row is not None else (None, None)
        dialog = TermPicker(self, *dates)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.term != (format_term(row) if row else ""):
            self.proxy.setData(index, dialog.term, EDIT)
        dialog.deleteLater()

    def show_message(self, message):
        self.status.setText(message)
        self.status.setVisible(bool(message))

    def set_warning_days(self, value):
        self.model.warning_days = value
        self.store.set_setting("payment_warning_days", value)
        self.refresh_payment_states()

    def refresh_payment_states(self):
        self.table.viewport().update()
        self.proxy.invalidateFilter()

    def clear_filters(self):
        self.proxy.filters.clear()
        for _, editor in self.filter_widgets:
            if isinstance(editor, QComboBox): editor.setCurrentIndex(0)
            else: editor.clear()
        self.filter_criteria.clear()
        self.proxy.invalidateFilter()
        self.update_visible_count()

    def update_visible_count(self, *_):
        if not hasattr(self, "proxy"):
            return
        visible = 0
        for row in range(self.proxy.rowCount()):
            source_row = self.proxy.mapToSource(self.proxy.index(row, 0)).row()
            if self.model.task(source_row) is not None:
                visible += 1
        self.visible_count.setText(f"Pozycje pasujące do filtrów: {visible} z {len(self.model.rows)}")

    def scroll_to_first_record(self):
        if self.model.rows:
            self.table.verticalScrollBar().setValue(self.table.verticalScrollBar().minimum())
            self.table.scrollToTop()
            first = self.proxy.index(0, 0)
            if first.isValid():
                self.table.scrollTo(first, QAbstractItemView.ScrollHint.PositionAtTop)
                self.table.setCurrentIndex(first)
                self.table.verticalScrollBar().setValue(self.table.verticalScrollBar().minimum())

    def open_row_menu(self, position):
        index = self.table.indexAt(position)
        if not index.isValid():
            return
        source = self.proxy.mapToSource(index)
        entry = self.model.task(source.row())
        if entry is None:
            return
        menu = QMenu(self.table)
        remove_action = menu.addAction("Usuń cały wiersz")
        if menu.exec(self.table.viewport().mapToGlobal(position)) is remove_action:
            self.delete_entries([entry["id"]])

    def delete_entries(self, entry_ids):
        answer = QMessageBox.question(
            self, "Usuń pozycje", f"Usunąć wybrane pozycje ({len(entry_ids)})? Tej operacji nie można cofnąć.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            rows = self.store.delete_training_entries(self.task_id, entry_ids)
            self.model.load(rows)
            self.data_saved.emit()
            self.update_visible_count()
            self.scroll_to_first_record()
            self.show_message(f"Usunięto pozycji: {len(entry_ids)}.")
        except (OSError, sqlite3.Error, ValueError) as error:
            self.show_message(str(error))

    def save_column_widths(self, key):
        header = self.table.horizontalHeader()
        self.store.set_setting(key, json.dumps([header.sectionSize(i) for i in range(len(COLUMNS))]))

    def layout_filter_row(self):
        self.filter_header.layout_filters()

    def apply_inline_filter(self, column, value):
        criteria = {}
        try:
            if column == PAID and value != "Wszystkie":
                criteria["paid"] = value == "Tak"
            elif column in (AMOUNT, TERM, PAYMENT_DATE) and value.strip():
                parts = re.split(r"\s*(?:–|—|\.\.)\s*", value.strip(), maxsplit=1)
                for key, raw in zip(("min", "max"), parts):
                    if raw:
                        criteria[key] = parse_amount(raw) if column == AMOUNT else date.fromisoformat(parse_payment_date(raw))
            elif column not in (AMOUNT, TERM, PAYMENT_DATE, PAID) and value.strip():
                criteria["text"] = value.strip()
        except ValueError:
            self.proxy.set_filter(column, {})
            self.filter_criteria.pop(column, None)
            _, editor = self.filter_widgets[column]
            editor.setStyleSheet("")
            self.update_visible_count()
            return
        self.proxy.set_filter(column, criteria)
        self.filter_criteria[column] = criteria
        _, editor = self.filter_widgets[column]
        editor.setStyleSheet("")
        self.filter_bar.update()
        self.update_visible_count()

    def reset_column_widths(self):
        header = self.table.horizontalHeader()
        defaults = (50, 140, 120, 400, 230, 200, 180, 110)
        header.blockSignals(True)
        for column, width in enumerate(defaults):
            header.resizeSection(column, width)
        header.blockSignals(False)
        self.save_column_widths(self.width_key)


    def report_data(self):
        columns = tuple(ReportColumn(title, width, index == AMOUNT)
                        for index, (title, width) in enumerate(zip(COLUMNS, (7, 17, 15, 30, 25, 22, 23, 12))))
        # Zestawienie zawiera także pozycje niewidoczne po zastosowaniu filtra.
        column = max(NUMBER, self.proxy.sortColumn())
        keys = sorted(range(len(self.model.rows)),
                      key=lambda row: self.model.sort_key(row, column),
                      reverse=self.proxy.sortOrder() == Qt.SortOrder.DescendingOrder)
        ordered_entries = [self.model.rows[row] for row in keys]
        rows = []
        for row in keys:
            entry = self.model.rows[row]
            rows.append((row + 1, entry["contract"], entry["amount_grosze"],
                         entry["title"], format_term(entry), entry["participant"],
                         date.fromisoformat(entry["planned_payment_date"]) if entry["planned_payment_date"] else None,
                         "Tak" if entry["paid"] else "Nie"))
        totals = self.store.training_totals(self.task_id)
        total_amount = totals["engaged_grosze"]
        total_paid = totals["paid_grosze"]
        colors = tuple(payment_status(entry, self.model.warning_days) for entry in ordered_entries)
        colors = tuple(color if color in ("upcoming", "overdue") else "" for color in colors)
        return columns, tuple(rows), ("", "RAZEM", total_amount, "", "", "", "", ""), (
            ("Limit", self.limit), ("Zaangażowanie", total_amount), ("Zapłacono", total_paid),
        ), colors
