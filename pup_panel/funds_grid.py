"""Model arkusza, edycja i obsługa schowka."""

import csv
from datetime import datetime
import io
import re
import sqlite3

from PySide6.QtCore import (
    QAbstractTableModel, QEvent, QModelIndex, QPersistentModelIndex, QSortFilterProxyModel, Qt, Signal,
)
from PySide6.QtGui import QBrush, QColor, QFont, QKeySequence
from PySide6.QtWidgets import QApplication, QAbstractItemDelegate, QLineEdit, QStyle, QStyledItemDelegate, QTableView

from .report_export import format_amount

COLUMNS = (
    "Lp.", "Kod zadania", "Nazwa zadania", "Limit", "Zaangażowanie",
    "Różnica\n(limit-angaż)", "Wydatki z ewidencji", "Różnica\n(limit-wydatki)",
    "Angaż na\nkolejny rok", "Data aktualizacji",
)
POSITION, CODE, NAME, LIMIT, ENGAGED, ENGAGED_GAP, LEDGER, EXPENSE_GAP, NEXT_YEAR, UPDATED = range(len(COLUMNS))
FIELDS = {POSITION: "position", CODE: "code", NAME: "name", LIMIT: "limit_grosze"}
COMPUTED = {ENGAGED: "engaged_grosze", LEDGER: "ledger_grosze", NEXT_YEAR: "next_year_grosze",
            UPDATED: "ledger_updated_at"}
DIFFERENCES = (ENGAGED_GAP, EXPENSE_GAP)
ALIGN_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
DISPLAY = Qt.ItemDataRole.DisplayRole
EDIT = Qt.ItemDataRole.EditRole


def parse_amount(text):
    text = text.strip().replace("\u00a0", " ").replace("\u202f", " ")
    match = re.fullmatch(r"([0-9]{1,17}|[0-9]{1,3}(?: [0-9]{3}){1,5})(?:,([0-9]{1,2}))?", text)
    if not match:
        raise ValueError("Wpisz kwotę w formacie 1 234,56.")
    whole, fraction = match.groups()
    grosze = int(whole.replace(" ", "")) * 100 + int((fraction or "").ljust(2, "0"))
    if grosze > 2**63 - 1:
        raise ValueError("Kwota przekracza zakres zapisu.")
    return grosze


class SheetModel(QAbstractTableModel):
    columns = ()
    has_total = True
    message = Signal(str)

    def __init__(self, save, parent):
        super().__init__(parent)
        self.save = save
        self.rows = []
        self.ready = False
        self.draft = {}

    def load(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.ready = True
        self.draft.clear()
        self.recalculate()
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return len(self.rows) + 1 + self.has_total if self.ready and not parent.isValid() else 0

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def task(self, row):
        return self.rows[row] if 0 <= row < len(self.rows) else None

    def headerData(self, section, orientation, role=DISPLAY):
        if orientation == Qt.Orientation.Horizontal:
            if role == DISPLAY:
                return self.columns[section]
        return super().headerData(section, orientation, role)

    def update_rows(self, rows):
        previous = self.rows
        existing = len(previous)
        if len(rows) > existing:
            self.beginInsertRows(QModelIndex(), existing, len(rows) - 1)
            self.rows = rows
            self.recalculate()
            self.endInsertRows()
        else:
            self.rows = rows
            self.recalculate()
        for row, (old, new) in enumerate(zip(previous, rows)):
            if old != new:
                self.update_range(row, row)

    def update_range(self, start, end):
        self.dataChanged.emit(self.index(start, 0), self.index(end, len(self.columns) - 1))


    def finish_edit(self):
        self.update_range(len(self.rows), len(self.rows) + self.has_total)
        self.message.emit("")

    def pinned_rank(self, row):
        return (1 if self.has_total and row == len(self.rows) else 2) if row >= len(self.rows) else 0


class FundsModel(SheetModel):
    columns = COLUMNS
    position_changed = Signal()

    def recalculate(self):
        self.totals = {}
        for column in (LIMIT, ENGAGED, NEXT_YEAR, *DIFFERENCES, LEDGER):
            values = [self.row_value(row, column) for row in self.rows]
            known = [value for value in values if value is not None]
            self.totals[column] = sum(known) if known else None

    def row_value(self, row, column):
        if column in DIFFERENCES:
            key = "engaged_grosze" if column == ENGAGED_GAP else "ledger_grosze"
            return row["limit_grosze"] - (row.get(key) or 0)
        return row.get(FIELDS.get(column) or COMPUTED.get(column))

    def headerData(self, section, orientation, role=DISPLAY):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.ToolTipRole:
            if section == LEDGER:
                return "Suma opłaconych pozycji arkusza szczegółowego."
            if section == EXPENSE_GAP:
                return "Limit pomniejszony o wydatki z ewidencji."
            if section == NEXT_YEAR:
                return "Część zaangażowania zaplanowana na miesiące następnego roku."
        return super().headerData(section, orientation, role)

    def flags(self, index):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        flags = super().flags(index)
        if index.row() != len(self.rows) and index.column() in FIELDS:
            flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def value(self, row, column):
        if row == len(self.rows):
            if column == NAME:
                return "RAZEM"
            return self.totals.get(column) if column >= LIMIT else ""
        return self.draft.get(FIELDS.get(column)) if row > len(self.rows) else self.row_value(self.rows[row], column)

    def data(self, index, role=DISPLAY):
        if not index.isValid():
            return None
        row, column = index.row(), index.column()
        total = row == len(self.rows)
        draft = row > len(self.rows)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if column == POSITION:
                return Qt.AlignmentFlag.AlignCenter
            if column >= LIMIT:
                return ALIGN_RIGHT
        if role == Qt.ItemDataRole.FontRole and total:
            font = QFont("Segoe UI", 10)
            font.setBold(True)
            return font
        value = self.value(row, column)
        if role == Qt.ItemDataRole.ForegroundRole and column in DIFFERENCES and value is not None:
                return QBrush(QColor("#68D5A5" if value > 0 else "#E57373" if value < 0 else "#E8EEF5"))
        if role == Qt.ItemDataRole.BackgroundRole:
            if column in DIFFERENCES:
                return QBrush(QColor("#20334C" if total else "#192537"))
            if total:
                return QBrush(QColor("#151F2E"))
        if role == Qt.ItemDataRole.ToolTipRole:
            if draft:
                return "Nowe zadanie. Zatwierdź nazwę, aby je dodać."
            if column in (POSITION, CODE, NAME):
                return value
        if role not in (DISPLAY, EDIT):
            return None
        if value is None:
            if draft and column == NAME and role == DISPLAY:
                return "Wpisz nazwę nowego zadania"
            return "—" if role == DISPLAY and not draft and column >= LIMIT else ""
        if column < LIMIT:
            return str(value)
        if column == UPDATED:
            return datetime.fromisoformat(value).strftime("%d.%m.%Y")
        return format_amount(value)

    def setData(self, index, value, role=EDIT):
        if role != EDIT or not self.flags(index) & Qt.ItemFlag.ItemIsEditable:
            return False
        return self.apply_cells({index.row(): {index.column(): value}})

    def apply_cells(self, cells):
        """Połącz edycje wierszy i sprawdź cały zakres przed zapisem."""
        draft_row = len(self.rows) + 1
        pending = self.draft.copy()
        edits = []
        try:
            for row, values in sorted(cells.items()):
                changes = self.validate_row(row, values)
                if row == draft_row:
                    pending.update(changes)
                    if pending.get("name"):
                        edits.append((None, pending))
                        pending = {}
                elif row > draft_row:
                    if not changes.get("name"):
                        raise ValueError("Każde wklejane zadanie musi mieć nazwę.")
                    edits.append((None, changes))
                elif changes:
                    edits.append((self.rows[row]["id"], changes))
            if edits:
                self.update_rows(self.save(edits))
        except (ValueError, sqlite3.Error, OSError) as error:
            self.message.emit(str(error))
            return False
        self.draft = pending
        self.finish_edit()
        if any("position" in changes for _, changes in edits):
            self.position_changed.emit()
        return True

    def validate_row(self, row, values):
        changes = {}
        for column, value in values.items():
            value = str(value).strip()
            if row == len(self.rows) or column not in FIELDS:
                if value:
                    raise ValueError("Wklejany zakres obejmuje komórkę tylko do odczytu.")
                continue
            if column == NAME and not value and row < len(self.rows):
                raise ValueError("Wpisz nazwę zadania.")
            if column in (CODE, NAME) and any(char in value for char in "\n\r\t"):
                raise ValueError("Kod i nazwa zadania muszą mieścić się w jednym wierszu.")
            if column == POSITION:
                if not value and row >= len(self.rows):
                    continue
                if not re.fullmatch(r"[1-9][0-9]{0,8}", value):
                    raise ValueError("Wpisz dodatnią liczbę porządkową.")
                value = int(value)
            if column >= LIMIT:
                value = parse_amount(value) if value else 0
            changes[FIELDS[column]] = value
        return changes


    def sort_key(self, row, column):
        value = self.value(row, column)
        if column in (CODE, NAME, UPDATED):
            return (value or "").casefold()
        return (value is not None, value or 0)


class FundsSort(QSortFilterProxyModel):
    def lessThan(self, left, right):
        model = self.sourceModel()
        left_kind = model.pinned_rank(left.row())
        right_kind = model.pinned_rank(right.row())
        if left_kind != right_kind:
            if self.sortOrder() == Qt.SortOrder.AscendingOrder:
                return left_kind < right_kind
            return right_kind < left_kind
        if left_kind:
            return False
        return model.sort_key(left.row(), left.column()) < model.sort_key(right.row(), right.column())

    def filterAcceptsRow(self, row, parent):
        return bool(self.sourceModel().pinned_rank(row)) or super().filterAcceptsRow(row, parent)


class FundsDelegate(QStyledItemDelegate):
    expense_columns = ()

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        if index == self.parent().currentIndex():
            option.state |= QStyle.StateFlag.State_Selected
        else:
            option.state &= ~QStyle.StateFlag.State_Selected
        proxy = index.model()
        if index.column() in self.expense_columns and proxy.mapToSource(index).row() < len(proxy.sourceModel().rows):
            option.backgroundBrush = QBrush(QColor("#151F2E" if index.row() % 2 == 0 else "#182536"))

    def eventFilter(self, editor, event):
        if (isinstance(editor, QLineEdit) and event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab, Qt.Key.Key_Backtab)):
            table = self.parent()
            proxy = table.model()
            source = QPersistentModelIndex(proxy.mapToSource(table.currentIndex()))
            count = len(proxy.sourceModel().rows)
            self.commitData.emit(editor)
            self.closeEditor.emit(editor, QAbstractItemDelegate.EndEditHint.NoHint)
            table.after_edit(source, count, event)
            return True
        return super().eventFilter(editor, event)


class FundsTable(QTableView):
    restricted_name_column = None

    def is_draft(self, index):
        proxy = self.model()
        return index.isValid() and proxy.sourceModel().pinned_rank(proxy.mapToSource(index).row()) == 2

    def edit(self, index, trigger=None, event=None):
        if trigger is None:
            return super().edit(index)
        if index.column() == self.restricted_name_column and not self.is_draft(index):
            if trigger in (self.EditTrigger.EditKeyPressed, self.EditTrigger.DoubleClicked, self.EditTrigger.AnyKeyPressed):
                return False
        return super().edit(index, trigger, event)

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.StandardKey.Copy):
            self.copy_cells()
        elif event.matches(QKeySequence.StandardKey.Paste):
            self.paste_cells()
        elif (event.key() == Qt.Key.Key_F2 and self.currentIndex().column() == self.restricted_name_column
              and not self.is_draft(self.currentIndex())):
            event.accept()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            current = self.currentIndex()
            if current.column() == self.restricted_name_column and self.is_draft(current):
                self.edit(current)
            else:
                self.move_down()
        else:
            super().keyPressEvent(event)

    def move_down(self):
        current = self.currentIndex()
        if current.isValid() and current.row() + 1 < self.model().rowCount():
            self.setCurrentIndex(self.model().index(current.row() + 1, current.column()))

    def after_edit(self, source, count, event):
        proxy = self.model()
        model = proxy.sourceModel()
        if source.isValid():
            if source.row() > count and len(model.rows) > count:
                index = model.index(len(model.rows) - 1, source.column())
            else:
                index = QModelIndex(source)
            current = proxy.mapFromSource(index)
            if current.isValid():
                self.setCurrentIndex(current)
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.move_down()
        else:
            backwards = event.key() == Qt.Key.Key_Backtab or event.modifiers() & Qt.KeyboardModifier.ShiftModifier
            action = self.CursorAction.MovePrevious if backwards else self.CursorAction.MoveNext
            self.setCurrentIndex(self.moveCursor(action, Qt.KeyboardModifier.NoModifier))

    def copy_cells(self):
        selected = {(index.row(), index.column()) for index in self.selectedIndexes()}
        if not selected:
            return
        rows, columns = zip(*selected)
        stream = io.StringIO(newline="")
        writer = csv.writer(stream, delimiter="\t")
        for row in range(min(rows), max(rows) + 1):
            writer.writerow(
                self.model().index(row, column).data(EDIT) if (row, column) in selected else ""
                for column in range(min(columns), max(columns) + 1)
            )
        QApplication.clipboard().setText(stream.getvalue())

    def paste_cells(self):
        current = self.currentIndex()
        if not current.isValid():
            return
        proxy = self.model()
        model = proxy.sourceModel()
        cells = {}
        try:
            reader = csv.reader(io.StringIO(QApplication.clipboard().text()), delimiter="\t", strict=True)
            for offset, values in enumerate(reader):
                if not values:
                    continue
                last_column = current.column() + len(values)
                if last_column > proxy.columnCount():
                    raise ValueError("Wklejany zakres wykracza poza kolumny tabeli.")
                view_row = current.row() + offset
                if view_row >= proxy.rowCount() and current.row() != proxy.rowCount() - 1:
                    raise ValueError("Aby wkleić nowe pozycje, zacznij od pustego wiersza.")
                if view_row < proxy.rowCount():
                    row = proxy.mapToSource(proxy.index(view_row, current.column())).row()
                    if model.pinned_rank(row) == 1:
                        raise ValueError("Wiersz RAZEM jest tylko do odczytu.")
                else:
                    row = len(model.rows) + model.has_total + offset
                cells[row] = dict(enumerate(values, current.column()))
        except (csv.Error, ValueError) as error:
            model.message.emit(str(error))
            return
        if cells:
            model.apply_cells(cells)
