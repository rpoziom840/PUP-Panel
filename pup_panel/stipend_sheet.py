"""Arkusz umów stażowych i miesięcznych list wypłat."""

from datetime import date
import json
import sqlite3

from PySide6.QtCore import QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QHeaderView, QHBoxLayout, QLabel, QLineEdit, QMenu,
    QMessageBox, QPushButton, QSpinBox, QStyledItemDelegate, QTableWidget, QTableWidgetItem, QTreeWidgetItem,
    QVBoxLayout, QWidget,
)

from .funds_grid import ALIGN_RIGHT, parse_amount
from .refund_schedule import display_refund_period
from .refund_sheet import (
    ALERT_PRIORITY, CHECK, DATA_ROLE, PAYMENT_COLORS, SCHEDULE_TABLE_STYLE, UNCHECK,
    AgreementDelegate, AgreementItem, RefundTable, TranchesButton, amount_text, confirm_agreement_deletion,
    deadline_brush, deadline_color_state,
)
from .report_export import ReportColumn, format_amount
from .stipend_schedule import (DEFAULT_LIST_DAYS, LIST_DAYS_SETTING, TRAINING_LAYOUT, active_stipend_lists,
                               stipend_due, stipend_months)
from .term_picker import TermPicker
from .training_sheet import CenteredCheckboxCells, DatePicker, FilterHeader, parse_payment_date, summary_cards


HEADERS = ("Lp.", "Nr umowy", "Kwota", "Miesiące", "Beneficjent", "Termin stażu", "Uczestnik", "Listy")
FIELDS = ("contract", "amount_grosze", "month_count", "beneficiary", "starts_on", "participant")
TRAINING_HEADERS = ("Lp.", "Nr umowy", "Kwota", "Miesiące", "Uczestnik", "Termin szkolenia", "Listy")
TRAINING_FIELDS = ("contract", "amount_grosze", "month_count", "participant", "starts_on")
DEFAULT_WIDTHS = (50, 130, 130, 85, 270, 230, 220, 125)
TRAINING_WIDTHS = (50, 130, 130, 85, 240, 230, 125)
WIDTH_SETTING = "table_widths_stipend_agreements"
TERM_COLUMN, LISTS_COLUMN = 5, 7
LIST_HEADERS = ("Miesiąc listy", "Kwota stypendium", "Planowany termin zapłaty", "Zapłacona")
REPORT_WIDTHS = {"Lp.": 5, "Nr umowy": 14, "Kwota": 14, "Miesiące": 9, "Beneficjent": 22, "Uczestnik": 18,
                 "Termin stażu": 23, "Termin szkolenia": 23, "Miesiąc listy": 12, "Kwota stypendium": 15,
                 "Planowany termin zapłaty": 20, "Zapłacona": 10}


class ListsButton(QPushButton):
    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            event.accept()
        else:
            super().keyPressEvent(event)


class StipendAgreementItem(AgreementItem):
    numeric_fields = ("amount_grosze", "month_count")

    def __init__(self, tree, fields):
        self.fields = fields
        super().__init__(tree)


class StipendAgreementTable(RefundTable):
    date_column = TERM_COLUMN


class StipendListDelegate(CenteredCheckboxCells, QStyledItemDelegate):
    checkbox_columns = (3,)


class StipendListEditor(QTableWidget):
    def __init__(self, save):
        super().__init__(0, len(LIST_HEADERS))
        self.save = save
        self.setItemDelegate(StipendListDelegate(self))
        self.setHorizontalHeaderLabels(LIST_HEADERS)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.verticalHeader().setDefaultSectionSize(32)
        self.verticalHeader().hide()
        self.setAlternatingRowColors(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        for column, width in enumerate((140, 180, 218, 112)):
            self.setColumnWidth(column, width)
        self.itemChanged.connect(self.commit)
        self.cellClicked.connect(self.pick_due)

    def load(self, agreement, days, warning_days):
        self.months = stipend_months(agreement)
        self.entries = {entry["month"]: entry for entry in active_stipend_lists(agreement)}
        self.days = days
        with QSignalBlocker(self):
            self.setRowCount(len(self.months))
            for row, month in enumerate(self.months):
                entry = self.entries.get(month, {})
                cells = [self.item(row, column) for column in range(self.columnCount())]
                if cells[0] is None:
                    cells = [QTableWidgetItem() for _ in LIST_HEADERS]
                    for column, cell in enumerate(cells):
                        if column in (0, 3):
                            cell.setFlags(cell.flags() & ~Qt.ItemFlag.ItemIsEditable)
                        self.setItem(row, column, cell)
                    cells[1].setTextAlignment(ALIGN_RIGHT)
                    cells[2].setToolTip("Kliknij, aby zmienić termin. Wyczyszczenie daty przywraca termin z ustawienia „Na listę”.")
                cells[0].setText(f"{month[5:]}.{month[:4]}")
                cells[1].setText(amount_text(entry.get("amount_grosze")))
                cells[2].setText(f"{stipend_due(entry | {'month': month}, days):%d.%m.%Y}")
                cells[3].setCheckState(CHECK if entry.get("paid") else UNCHECK)
        self.setFixedHeight(min(len(self.months), 10) * self.verticalHeader().defaultSectionSize() + 38)
        self.refresh_colors(warning_days)

    def refresh_colors(self, warning_days):
        with QSignalBlocker(self):
            for row, month in enumerate(self.months):
                entry = self.entries.get(month)
                state = (deadline_color_state(stipend_due(entry, self.days), entry["paid"], warning_days)
                         if entry and entry["amount_grosze"] is not None else "")
                for column in range(self.columnCount()):
                    self.item(row, column).setBackground(deadline_brush(state))

    def commit(self, item):
        field = {1: "amount_grosze", 2: "payment_override", 3: "paid"}.get(item.column())
        if field:
            self.save(self.months[item.row()], field, item.text().strip(), item.checkState() == CHECK)

    def pick_due(self, row, column):
        if column != 2:
            return
        month = self.months[row]
        entry = self.entries.get(month, {}) | {"month": month}
        dialog = DatePicker(self, stipend_due(entry, self.days).isoformat(), title="Planowany termin zapłaty listy")
        if dialog.exec() == QDialog.DialogCode.Accepted:
            if dialog.value != stipend_due(entry, self.days).isoformat() or entry.get("payment_override"):
                self.save(month, "payment_override", dialog.value or "", False)
        dialog.deleteLater()


class StipendListPane(QWidget):
    def __init__(self, save, open_calculator):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 5, 6, 8)
        self.editor = StipendListEditor(save)
        layout.addWidget(self.editor)
        self.calculator = TranchesButton("Kalkulator")
        self.calculator.setToolTip("Kliknij dwukrotnie lub naciśnij Enter, aby otworzyć kalkulator.")
        self.calculator.toggle_requested.connect(open_calculator)
        layout.addWidget(self.calculator, 0, Qt.AlignmentFlag.AlignLeft)


class StipendSheet(QWidget):
    data_saved = Signal()
    calculator_requested = Signal(object)

    def __init__(self, task, store):
        super().__init__()
        self.task, self.store = task, store
        self.monitoring_layout = task["monitor_layout"]
        training = self.monitoring_layout == TRAINING_LAYOUT
        self.headers = TRAINING_HEADERS if training else HEADERS
        self.fields = TRAINING_FIELDS if training else FIELDS
        self.default_widths = TRAINING_WIDTHS if training else DEFAULT_WIDTHS
        self.width_setting = f"{WIDTH_SETTING}_training" if training else WIDTH_SETTING
        self.lists_column = len(self.headers) - 1
        self.term_label = self.headers[TERM_COLUMN]
        self.editable_columns = tuple(column for column, key in enumerate(self.fields, 1)
                                      if key in ("contract", "beneficiary", "participant"))
        self.agreements = {}
        self.items = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        cards, self.figures = summary_cards(("Limit", "Zaangażowanie", "Zapłacono"))
        layout.addLayout(cards)
        controls = QHBoxLayout()
        clear = QPushButton("Wyczyść filtry")
        reset = QPushButton("Domyślne szerokości")
        controls.addWidget(clear)
        controls.addWidget(reset)
        controls.addWidget(QLabel("Na listę"))
        self.list_days = QSpinBox()
        self.list_days.setAccessibleName("Na listę")
        self.list_days.setRange(0, 365)
        self.list_days.setSuffix(" dni")
        self.list_days.setValue(int(store.setting(LIST_DAYS_SETTING, DEFAULT_LIST_DAYS)))
        self.list_days.setToolTip("Liczba dni kalendarzowych od końca miesiąca listy.")
        controls.addWidget(self.list_days)
        controls.addStretch()
        self.visible_count = QLabel()
        self.visible_count.setStyleSheet("color:#9BAEC3;")
        controls.addWidget(self.visible_count)
        layout.addLayout(controls)

        self.table = StipendAgreementTable()
        self.table.setAccessibleName("Arkusz Stypendia szkoleniowe" if training else "Arkusz Stypendia stażowe")
        self.table.setFont(QFont("Segoe UI", 10))
        self.table.setColumnCount(len(self.headers))
        self.table.setHeaderLabels(self.headers)
        delegate = AgreementDelegate(self.table)
        delegate.editable_columns = self.editable_columns
        self.table.setItemDelegate(delegate)
        self.table.setRootIsDecorated(False)
        self.table.setExpandsOnDoubleClick(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed
                                   | QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setStyleSheet(SCHEDULE_TABLE_STYLE)
        self.header = FilterHeader(Qt.Orientation.Horizontal, self.table)
        self.table.setHeader(self.header)
        self.header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.header.setStretchLastSection(False)
        for title in self.headers[:-1]:
            field = QLineEdit()
            field.setAccessibleName(f"Filtruj: {title}")
            field.setPlaceholderText("Filtruj")
            field.textChanged.connect(self.apply_filters)
            self.header.add_filter(field)
        paid = QComboBox()
        paid.setAccessibleName("Filtruj: Listy")
        paid.addItems(("Wszystkie", "Z zapłatą", "Do zapłaty"))
        paid.currentIndexChanged.connect(self.apply_filters)
        self.header.add_filter(paid)
        try:
            widths = json.loads(store.setting(self.width_setting, "null"))
        except ValueError:
            widths = None
        self.set_widths(widths if isinstance(widths, list) and len(widths) == len(self.headers) else self.default_widths)
        self.header.sectionResized.connect(self.save_widths)
        self.table.setSortingEnabled(True)
        self.table.sortItems(0, Qt.SortOrder.AscendingOrder)
        layout.addWidget(self.table, 1)
        self.status = QLabel()
        self.status.setObjectName("budgetMessage")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.show_message("")
        hint = QLabel("Kliknij „Listy”, aby rozwinąć wiersze. Dwuklik „Kalkulator” otwiera obliczenia dla umowy.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#9BAEC3;")
        layout.addWidget(hint)
        self.reload()
        self.table.itemChanged.connect(self.commit_agreement)
        self.table.itemClicked.connect(lambda item, column: self.pick_term(item) if column == TERM_COLUMN else None)
        self.table.start_requested.connect(self.pick_term)
        self.table.remove_requested.connect(self.delete_agreement)
        clear.clicked.connect(self.clear_filters)
        reset.clicked.connect(self.reset_widths)
        self.list_days.valueChanged.connect(self.change_list_days)
        timer = QTimer(self)
        timer.timeout.connect(self.refresh_colors)
        timer.start(60_000)
        QTimer.singleShot(0, self.header.layout_filters)

    @property
    def warning_days(self):
        return int(self.store.setting("payment_warning_days", "3"))

    def show_message(self, message):
        self.status.setText(message)
        self.status.setVisible(bool(message))

    def set_widths(self, widths):
        with QSignalBlocker(self.header):
            for column, (width, default) in enumerate(zip(widths, self.default_widths)):
                self.table.setColumnWidth(column, width if isinstance(width, int) and width > 0 else default)
        self.header.layout_filters()

    def save_widths(self, *_):
        self.store.set_setting(self.width_setting, json.dumps([self.table.columnWidth(i) for i in range(len(self.headers))]))

    def reset_widths(self):
        self.set_widths(self.default_widths)
        self.save_widths()

    def clear_filters(self):
        for _, editor in self.header.filter_widgets:
            with QSignalBlocker(editor):
                if isinstance(editor, QLineEdit):
                    editor.clear()
                else:
                    editor.setCurrentIndex(0)
        self.apply_filters()

    def apply_filters(self, *_):
        editors = [editor for _, editor in self.header.filter_widgets]
        fragments = [editor.text().strip().casefold() for editor in editors[:-1]]
        paid = editors[-1].currentIndex()
        visible = 0
        for agreement_id, item in self.items.items():
            active = active_stipend_lists(self.agreements[agreement_id])
            matches = all(fragment in item.text(i).casefold() for i, fragment in enumerate(fragments)) and (
                not paid or any(entry["amount_grosze"] is not None and bool(entry["paid"]) == (paid == 1) for entry in active))
            item.setHidden(not matches)
            visible += int(matches)
        self.visible_count.setText(f"Pozycje pasujące do filtrów: {visible} z {len(self.items)}")

    def reload(self):
        rows = self.store.stipend_rows(self.task["id"], self.monitoring_layout)
        self.agreements = {row["id"]: row for row in rows}
        with QSignalBlocker(self.table):
            self.table.clear()
            self.items.clear()
            for number, agreement in enumerate(rows, 1):
                item = StipendAgreementItem(self.table, self.fields)
                item.setText(0, str(number))
                self.items[agreement["id"]] = item
                self.fill_item(item, agreement)
                self.add_lists_button(item, agreement["id"])
            self.fill_item(StipendAgreementItem(self.table, self.fields), {})
        self.refresh_totals()

    def add_lists_button(self, item, agreement_id):
        button = ListsButton("Listy ▸")
        button.setToolTip("Rozwiń lub zwiń listy wypłat.")
        button.clicked.connect(lambda: self.toggle_lists(item))
        button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        button.customContextMenuRequested.connect(lambda point: self.history_menu(agreement_id, button.mapToGlobal(point)))
        self.table.setItemWidget(item, self.lists_column, button)

    def history_menu(self, agreement_id, position):
        agreement = self.agreements[agreement_id]
        active = {entry["month"] for entry in active_stipend_lists(agreement)}
        history = [entry for entry in agreement["lists"] if entry["month"] not in active]
        menu = QMenu(self)
        if history:
            menu.addAction(f"Historia list spoza okresu ({len(history)})", lambda: self.show_history(history))
        menu.addAction("Usuń cały wiersz", lambda: self.delete_agreement(self.items[agreement_id]))
        menu.exec(position)

    def delete_agreement(self, item):
        agreement = item.data(0, DATA_ROLE)
        if not confirm_agreement_deletion(self, agreement, "listy wypłat, w tym pozycje historyczne"):
            return
        try:
            self.store.delete_agreement(self.task["id"], agreement["id"], self.monitoring_layout)
            self.reload()
            self.data_saved.emit()
            self.show_message("Usunięto umowę i jej listy wypłat.")
        except (ValueError, OSError, sqlite3.Error) as error:
            self.show_message(str(error))

    def show_history(self, history):
        dialog = QDialog(self)
        dialog.setWindowTitle("Listy spoza bieżącego okresu umowy")
        dialog.resize(705, 310)
        layout = QVBoxLayout(dialog)
        table = QTableWidget(len(history), len(LIST_HEADERS))
        table.setHorizontalHeaderLabels(LIST_HEADERS)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        for row, entry in enumerate(history):
            month = entry["month"]
            values = (f"{month[5:]}.{month[:4]}", amount_text(entry["amount_grosze"]),
                      f"{stipend_due(entry, self.list_days.value()):%d.%m.%Y}", "Tak" if entry["paid"] else "Nie")
            for column, value in enumerate(values):
                table.setItem(row, column, QTableWidgetItem(value))
        table.resizeColumnsToContents()
        layout.addWidget(table)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.button(QDialogButtonBox.StandardButton.Close).setText("Zamknij")
        close.rejected.connect(dialog.reject)
        layout.addWidget(close)
        dialog.exec()
        dialog.deleteLater()

    def fill_item(self, item, agreement):
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
        active = active_stipend_lists(agreement) if agreement else []
        periods = stipend_months(agreement) if agreement else []
        values = agreement | {"amount_grosze": sum(entry["amount_grosze"] or 0 for entry in active) if active else None,
                              "month_count": len(periods), "period": display_refund_period(agreement)}
        item.setData(0, DATA_ROLE, values)
        item.setTextAlignment(2, ALIGN_RIGHT)
        item.setToolTip(3, "Liczba miesięcy kalendarzowych objętych okresem umowy.")
        texts = values | {"amount_grosze": amount_text(values["amount_grosze"]),
                          "month_count": str(len(periods)) if periods else "", "starts_on": values["period"]}
        for column, key in enumerate(self.fields, 1):
            item.setText(column, texts.get(key, ""))

    def commit_agreement(self, item, column):
        if item.parent() is None and column in self.editable_columns:
            key = self.fields[column - 1]
            value = item.text(column).strip()
            if value != item.data(0, DATA_ROLE).get(key, ""):
                self.save_agreement(item, {key: value})

    def pick_term(self, item):
        if item.parent() is not None:
            return
        data = item.data(0, DATA_ROLE)
        dialog = TermPicker(self, data.get("starts_on"), data.get("ends_on"), title=self.term_label)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.period != (data.get("starts_on"), data.get("ends_on")):
            self.save_agreement(item, dict(zip(("starts_on", "ends_on"), dialog.period)))
        dialog.deleteLater()

    def save_agreement(self, item, changes):
        agreement_id = item.data(0, DATA_ROLE).get("id")
        try:
            agreement_id, = self.store.apply_stipend_edits(self.task["id"], [(agreement_id, changes)],
                                                           layout=self.monitoring_layout)
        except (ValueError, OSError, sqlite3.Error) as error:
            with QSignalBlocker(self.table):
                self.fill_item(item, self.agreements.get(agreement_id, {}))
            self.show_message(str(error))
            return
        if agreement_id not in self.items:
            with QSignalBlocker(self.table):
                self.items[agreement_id] = item
                item.setText(0, str(len(self.items)))
                self.add_lists_button(item, agreement_id)
                self.fill_item(StipendAgreementItem(self.table, self.fields), {})
        self.refresh_agreement(agreement_id)
        self.show_message("")
        self.data_saved.emit()

    def open_calculator(self, item):
        agreement = self.agreements[item.data(0, DATA_ROLE)["id"]]
        if not agreement["starts_on"] or not agreement["ends_on"]:
            self.show_message("Uzupełnij okres umowy przed otwarciem kalkulatora.")
            return
        self.show_message("")
        self.calculator_requested.emit(agreement)

    def toggle_lists(self, item):
        agreement_id = item.data(0, DATA_ROLE)["id"]
        if not item.childCount():
            with QSignalBlocker(self.table):
                child = QTreeWidgetItem(item)
                child.setFirstColumnSpanned(True)
                child.setFlags(Qt.ItemFlag.ItemIsEnabled)
                pane = StipendListPane(lambda month, field, text, checked:
                                       self.save_list(agreement_id, month, field, text, checked),
                                       lambda: self.open_calculator(item))
                self.table.setItemWidget(child, 0, pane)
                self.refresh_list_editor(agreement_id)
        expanded = not item.isExpanded()
        item.setExpanded(expanded)
        self.table.itemWidget(item, self.lists_column).setText("Listy ▾" if expanded else "Listy ▸")
        if expanded:
            self.table.scrollToItem(item)

    def save_list(self, agreement_id, month, field, text, checked):
        try:
            if field == "amount_grosze":
                value = parse_amount(text) if text else None
            elif field == "payment_override":
                value = parse_payment_date(text)
            else:
                value = int(checked)
            self.store.save_stipend_list(self.task["id"], agreement_id, month, {field: value}, layout=self.monitoring_layout)
        except (ValueError, OSError, sqlite3.Error) as error:
            self.show_message(str(error))
            self.refresh_list_editor(agreement_id)
            return
        self.show_message("")
        self.refresh_agreement(agreement_id)
        self.data_saved.emit()

    def engage(self, agreement_id, inputs, amounts):
        agreement = self.agreements[agreement_id]
        replace_manual = False
        if any(entry["amount_manual"] and not entry["paid"] and entry["month"] in amounts
               and entry["amount_grosze"] != amounts[entry["month"]] for entry in active_stipend_lists(agreement)):
            dialog = QMessageBox(self)
            dialog.setWindowTitle("Zmień zaangażowanie")
            dialog.setIcon(QMessageBox.Icon.Question)
            dialog.setText("Niektóre niezapłacone listy mają ręcznie skorygowane kwoty.")
            dialog.setInformativeText("Czy zastąpić je kwotami z kalkulatora? Listy oznaczone jako zapłacone zachowają kwoty.")
            replace = dialog.addButton("Zastąp kwoty", QMessageBox.ButtonRole.AcceptRole)
            keep = dialog.addButton("Zachowaj korekty", QMessageBox.ButtonRole.ActionRole)
            cancel = dialog.addButton("Anuluj", QMessageBox.ButtonRole.RejectRole)
            dialog.setDefaultButton(keep)
            dialog.setEscapeButton(cancel)
            dialog.exec()
            if dialog.clickedButton() not in (replace, keep):
                return False
            replace_manual = dialog.clickedButton() is replace
        self.store.engage_stipend_lists(self.task["id"], agreement_id, inputs, amounts, layout=self.monitoring_layout,
                                        replace_manual=replace_manual)
        self.refresh_agreement(agreement_id)
        item = self.items[agreement_id]
        if not item.isExpanded():
            self.toggle_lists(item)
        self.data_saved.emit()
        return True

    def refresh_agreement(self, agreement_id):
        self.agreements = {row["id"]: row for row in self.store.stipend_rows(self.task["id"], self.monitoring_layout)}
        with QSignalBlocker(self.table):
            item = self.items[agreement_id]
            self.fill_item(item, self.agreements[agreement_id])
            self.refresh_list_editor(agreement_id)
        self.refresh_totals()

    def refresh_list_editor(self, agreement_id):
        child = self.items[agreement_id].child(0)
        if child is None:
            return
        pane = self.table.itemWidget(child, 0)
        pane.editor.load(self.agreements[agreement_id], self.list_days.value(), self.warning_days)
        child.setSizeHint(0, QSize(0, pane.sizeHint().height()))

    def change_list_days(self, value):
        self.store.set_setting(LIST_DAYS_SETTING, value)
        with QSignalBlocker(self.table):
            for agreement_id in self.items:
                self.refresh_list_editor(agreement_id)
        self.refresh_colors()

    def refresh_totals(self):
        entries = [entry for row in self.agreements.values() for entry in active_stipend_lists(row)]
        paid = sum(entry["amount_grosze"] for entry in entries if entry["paid"])
        engaged = sum(entry["amount_grosze"] or 0 for entry in entries)
        for label, amount in zip(self.figures, (self.task["limit_grosze"], engaged, paid)):
            label.setText(f"{format_amount(amount)} zł")
        self.apply_filters()
        self.refresh_colors()

    def refresh_colors(self):
        warning_days = self.warning_days
        with QSignalBlocker(self.table):
            for agreement_id, item in self.items.items():
                states = (deadline_color_state(stipend_due(entry, self.list_days.value()), entry["paid"], warning_days)
                          for entry in active_stipend_lists(self.agreements[agreement_id]) if entry["amount_grosze"] is not None)
                state = max(states, key=lambda value: ALERT_PRIORITY.get(value, 0), default="")
                for column in range(len(self.headers)):
                    item.setBackground(column, deadline_brush(state))
                button = self.table.itemWidget(item, self.lists_column)
                color = PAYMENT_COLORS.get(state)
                button.setStyleSheet(f"background-color:{color};" if color else "")
                if item.childCount():
                    self.table.itemWidget(item.child(0), 0).editor.refresh_colors(warning_days)

    def report_data(self):
        rows = []
        colors = []
        engaged = paid = 0
        days, warning_days = self.list_days.value(), self.warning_days
        for number, agreement in enumerate(self.store.stipend_rows(self.task["id"], self.monitoring_layout), 1):
            entries = active_stipend_lists(agreement)
            total = sum(entry["amount_grosze"] or 0 for entry in entries)
            engaged += total
            paid += sum(entry["amount_grosze"] for entry in entries if entry["paid"])
            values = agreement | {"amount_grosze": total, "month_count": len(stipend_months(agreement)),
                                  "starts_on": display_refund_period(agreement)}
            rows.append((number, *(values[field] for field in self.fields), "", None, None, ""))
            states = [deadline_color_state(stipend_due(entry, days), entry["paid"], warning_days)
                      if entry["amount_grosze"] is not None else "" for entry in entries]
            colors.append(max(states, key=lambda value: ALERT_PRIORITY.get(value, 0), default=""))
            for entry in entries:
                month = entry["month"]
                rows.append(("", agreement["contract"], *(None for _ in self.fields[1:]), f"{month[5:]}.{month[:4]}",
                             entry["amount_grosze"], stipend_due(entry, days),
                             "Tak" if entry["paid"] else "Nie"))
            colors.extend(states)
        columns = tuple(ReportColumn(title, REPORT_WIDTHS[title], title in ("Kwota", "Kwota stypendium"))
                        for title in (*self.headers[:-1], *LIST_HEADERS))
        totals = ("", "RAZEM", engaged, *(None for _ in self.fields[2:]), "", engaged, None, "")
        alerts = tuple(color if color in PAYMENT_COLORS else "" for color in colors)
        return columns, tuple(rows), totals, (("Limit", self.task["limit_grosze"]), ("Zapłacono", paid)), alerts
