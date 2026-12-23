"""Arkusz umów refundacji wynagrodzenia i przypisanych do nich transz."""

from datetime import date, datetime
import json
import re
import sqlite3

from PySide6.QtCore import QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QHeaderView, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox,
    QPushButton, QSpinBox, QStyledItemDelegate,
    QStyle, QStyleOptionViewItem, QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from .funds_grid import ALIGN_RIGHT, parse_amount
from .funds_store import REFUND_PLAN_FIELDS, REFUND_STATUS_DATES, TRANCHE_FLAGS
from .report_export import ReportColumn, format_amount
from .refund_schedule import (DEFAULT_DEADLINE_DAYS, FILING_DAYS_SETTING, PAYMENT_DAYS_SETTING, REFUND_MONTHS_MAX,
                              REFUND_MONTHS_MIN, display_refund_period, missing_wage_years, paid_refund_amount, refund_deadlines,
                              split_refund_tranches)
from .training_sheet import CenteredCheckboxCells, DatePicker, FilterHeader, parse_payment_date, payment_status, summary_cards


AGREEMENT_FIELDS = ("contract", "monthly_rate_grosze", "refund_months", "starts_on", "amount_grosze", "beneficiary", "participant")
AGREEMENT_HEADERS = ("Lp.", "Nr umowy", "Stawka refundacji", "Miesiące", "Początek refundacji", "Zaangażowanie",
                     "Nazwa beneficjenta", "Uczestnik", "Transze")
TRANCHE_GRID_FIELDS = ("refund_month", "amount_grosze", "filing_due", "submitted_on", "correction_on",
                       "planned_payment_date", *TRANCHE_FLAGS)
TRANCHE_HEADERS = ("Miesiąc refundacji", "Kwota refundacji", "Planowany termin złożenia", "Data wpływu", "Data wpływu korekty",
                   "Planowany termin zapłaty", "Złożony", "Korekta", "Zapłacony")
REPORT_HEADERS = tuple("Okres refundacji" if title == "Początek refundacji" else title
                       for title in AGREEMENT_HEADERS[:-1]) + TRANCHE_HEADERS + ("Kwota zapłacona",)
REPORT_FIELDS = ("number", *AGREEMENT_FIELDS, *TRANCHE_GRID_FIELDS, "paid_amount_grosze")
REPORT_COLUMNS = tuple(ReportColumn(label, width, key in ("monthly_rate_grosze", "amount_grosze", "paid_amount_grosze"))
                       for label, width, key in zip(REPORT_HEADERS,
                           (5, 14, 15, 9, 17, 15, 23, 18, 14, 14, 20, 13, 17, 19, 8, 8, 9, 15), REPORT_FIELDS))
DATA_ROLE = Qt.ItemDataRole.UserRole
CHECK = Qt.CheckState.Checked
UNCHECK = Qt.CheckState.Unchecked
MIN_TRANCHES = 6
DEFAULT_WIDTHS = (50, 125, 150, 88, 155, 140, 280, 186, 128)
WIDTH_SETTING = "table_widths_refund_contracts"
START_COLUMN = AGREEMENT_FIELDS.index("starts_on") + 1
RATE_COLUMN = AGREEMENT_FIELDS.index("monthly_rate_grosze") + 1
ENGAGEMENT_COLUMN = AGREEMENT_FIELDS.index("amount_grosze") + 1
TRANCHES_COLUMN = len(AGREEMENT_HEADERS) - 1
TRANCHE_DERIVED = ("filing_due", "planned_payment_date")
PAYMENT_COLORS = {"upcoming": "#59472d", "overdue": "#58383d"}
ALERT_PRIORITY = {"upcoming": 1, "overdue": 2}
RECEIPT_CAPTIONS = {"submitted_on": "Data wpływu wniosku", "correction_on": "Data wpływu korekty"}
SCHEDULE_TABLE_STYLE = """
    QTreeWidget {background:#151F2E; alternate-background-color:#182536; border:1px solid #29394D;}
    QTreeWidget::item {min-height:35px; border:0; border-right:1px solid #29394D; border-bottom:1px solid #29394D;}
    QTreeWidget::item:selected {background:#27476B;}
    QTreeWidget::item:focus {border:1px solid #3984DD;}
"""


def amount_text(amount):
    return "" if amount is None else format_amount(amount)


def tranche_month(text):
    if not text:
        return None
    for pattern in ("%m.%Y", "%Y-%m"):
        try:
            return datetime.strptime(text, pattern).strftime("%Y-%m")
        except ValueError:
            continue
    raise ValueError("Wpisz miesiąc refundacji w formacie MM.RRRR.")


def deadline_color_state(due, completed, warning_days):
    return payment_status({"paid": completed, "planned_payment_date": due.isoformat() if due else None}, warning_days)


def deadline_brush(status):
    color = PAYMENT_COLORS.get(status)
    return QBrush(QColor(color)) if color else QBrush()


def confirm_agreement_deletion(parent, agreement, linked_rows):
    dialog = QMessageBox(parent)
    dialog.setWindowTitle("Usuń cały wiersz")
    dialog.setIcon(QMessageBox.Icon.Warning)
    dialog.setTextFormat(Qt.TextFormat.PlainText)
    contract = agreement["contract"]
    dialog.setText(f"Usunąć umowę „{contract}”?" if contract else "Usunąć wybraną umowę?")
    dialog.setInformativeText(f"Usunięte zostaną także powiązane {linked_rows}. Tej operacji nie można cofnąć.")
    remove = dialog.addButton("Usuń wiersz", QMessageBox.ButtonRole.DestructiveRole)
    cancel = dialog.addButton("Anuluj", QMessageBox.ButtonRole.RejectRole)
    dialog.setDefaultButton(cancel)
    dialog.setEscapeButton(cancel)
    dialog.exec()
    confirmed = dialog.clickedButton() is remove
    dialog.deleteLater()
    return confirmed


class AgreementDelegate(QStyledItemDelegate):
    editable_columns = tuple(column for column in range(1, TRANCHES_COLUMN)
                             if column not in (START_COLUMN, ENGAGEMENT_COLUMN))

    def paint(self, painter, option, index):
        background = index.data(Qt.ItemDataRole.BackgroundRole)
        if not isinstance(background, QBrush) or background.style() == Qt.BrushStyle.NoBrush:
            super().paint(painter, option, index)
            return
        cell = QStyleOptionViewItem(option)
        self.initStyleOption(cell, index)
        rect = cell.rect.adjusted(0, 0, -1, -1)
        text_rect = rect.adjusted(5, 0, -5, 0)
        painter.save()
        painter.fillRect(cell.rect, background)
        painter.setPen(QColor("#29394D"))
        painter.drawLine(rect.bottomLeft(), rect.bottomRight())
        painter.drawLine(rect.topRight(), rect.bottomRight())
        painter.setFont(cell.font)
        painter.setPen(QColor("#E8EEF5"))
        text = cell.fontMetrics.elidedText(cell.text, cell.textElideMode, text_rect.width())
        painter.drawText(text_rect, cell.displayAlignment | Qt.AlignmentFlag.AlignVCenter, text)
        if cell.state & QStyle.StateFlag.State_Selected:
            painter.setPen(QColor("#3984DD"))
            painter.drawRect(rect)
        painter.restore()

    def createEditor(self, parent, option, index):
        if not index.parent().isValid() and index.column() in self.editable_columns:
            return super().createEditor(parent, option, index)
        return None


class RefundTable(QTreeWidget):
    start_requested = Signal(object)
    remove_requested = Signal(object)
    date_column = START_COLUMN

    def __init__(self):
        super().__init__()
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(
            lambda point: self.agreement_menu(self.itemAt(point), self.viewport().mapToGlobal(point)))

    def agreement_menu(self, item, position):
        if item is None or item.parent() is not None or not (item.data(0, DATA_ROLE) or {}).get("id"):
            return
        menu = QMenu(self)
        menu.addAction("Usuń cały wiersz", lambda: self.remove_requested.emit(item))
        menu.exec(position)

    def keyPressEvent(self, event):
        item = self.currentItem()
        if (item is not None and item.parent() is None and self.currentColumn() == self.date_column
                and event.key() in (Qt.Key.Key_F2, Qt.Key.Key_Enter, Qt.Key.Key_Return)):
            self.start_requested.emit(item)
            event.accept()
            return
        super().keyPressEvent(event)


class AgreementItem(QTreeWidgetItem):
    fields = AGREEMENT_FIELDS
    numeric_fields = ("monthly_rate_grosze", "amount_grosze", "refund_months")

    def __lt__(self, other):
        left, right = self.data(0, DATA_ROLE) or {}, other.data(0, DATA_ROLE) or {}
        header = self.treeWidget().header()
        draft = "id" not in left
        if draft != ("id" not in right):
            return draft == (header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder)
        column = header.sortIndicatorSection()
        if column == 0:
            return int(self.text(0) or 0) < int(other.text(0) or 0)
        if 1 <= column <= len(self.fields):
            key = self.fields[column - 1]
            if key in self.numeric_fields:
                return (left.get(key) or 0) < (right.get(key) or 0)
            if key == "starts_on":
                return (left.get(key) or "") < (right.get(key) or "")
        return self.text(column).casefold() < other.text(column).casefold()


class TranchesButton(QPushButton):
    toggle_requested = Signal()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.toggle_requested.emit()
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            if not event.isAutoRepeat():
                self.toggle_requested.emit()
            event.accept()
        else:
            super().keyPressEvent(event)


class TrancheDelegate(CenteredCheckboxCells, QStyledItemDelegate):
    checkbox_columns = tuple(TRANCHE_GRID_FIELDS.index(key) for key in TRANCHE_FLAGS)


class TrancheEditor(QWidget):
    def __init__(self, agreement, save, message, resize, settings):
        super().__init__()
        self.agreement_id = agreement["id"]
        self.save = save
        self.message = message
        self.resize_item = resize
        self.settings = settings
        self.rows = {}
        self.positions = []
        self.outside = []
        self.last_position = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 5, 6, 10)
        self.table = QTableWidget(0, len(TRANCHE_HEADERS))
        self.table.setItemDelegate(TrancheDelegate(self.table))
        self.table.setHorizontalHeaderLabels(TRANCHE_HEADERS)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setStretchLastSection(False)
        self.table.verticalHeader().setDefaultSectionSize(32)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for column, width in enumerate((134, 127, 175, 111, 139, 173, 76, 76, 83)):
            self.table.setColumnWidth(column, width)
        layout.addWidget(self.table)
        controls = QHBoxLayout()
        add = QPushButton("Dodaj transzę")
        add.clicked.connect(lambda: self.set_slots(self.table.rowCount() + 1))
        controls.addWidget(add)
        self.history_button = QPushButton()
        self.history_button.clicked.connect(self.show_history)
        controls.addWidget(self.history_button)
        controls.addStretch()
        layout.addLayout(controls)
        self.load_agreement(agreement)
        self.table.itemChanged.connect(self.commit)

    def load_agreement(self, agreement):
        self.agreement_end = agreement["ends_on"]
        active, self.outside = split_refund_tranches(agreement)
        self.rows = {tranche["position"]: dict(tranche) for tranche in active}
        self.positions = list(self.rows)
        self.last_position = max((tranche["position"] for tranche in agreement["tranches"]), default=0)
        self.history_button.setText(f"Pozycje poza okresem ({len(self.outside)})")
        self.history_button.setVisible(bool(self.outside))
        minimum = (agreement["refund_months"] if self.agreement_end and agreement["monthly_rate_grosze"]
                   and agreement["refund_months"] else MIN_TRANCHES)
        with QSignalBlocker(self.table):
            self.table.setRowCount(0)
        self.set_slots(max(minimum, len(self.rows)))

    def set_slots(self, count):
        while len(self.positions) < count:
            self.last_position += 1
            self.positions.append(self.last_position)
        with QSignalBlocker(self.table):
            first = self.table.rowCount()
            self.table.setRowCount(count)
            for row in range(first, count):
                self.table.setVerticalHeaderItem(row, QTableWidgetItem(str(row + 1)))
                for column, key in enumerate(TRANCHE_GRID_FIELDS):
                    item = QTableWidgetItem()
                    if key in TRANCHE_FLAGS:
                        item.setFlags((item.flags() | Qt.ItemFlag.ItemIsUserCheckable) & ~Qt.ItemFlag.ItemIsEditable)
                    elif key in TRANCHE_DERIVED:
                        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    elif key == "amount_grosze":
                        item.setTextAlignment(ALIGN_RIGHT)
                    self.table.setItem(row, column, item)
            self.table.setFixedHeight(count * self.table.verticalHeader().defaultSectionSize() + 48)
        self.render_tranches(self.settings)
        self.resize_item(self.sizeHint().height())

    def show_history(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Pozycje poza aktualnym okresem refundacji")
        dialog.resize(1080, 330)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Historia umowy. Te wpisy pochodzą z poprzednich okresów i nie wchodzą do bieżących sum."))
        table = QTableWidget(len(self.outside), len(TRANCHE_HEADERS))
        table.setHorizontalHeaderLabels(TRANCHE_HEADERS)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        filing_days, payment_days, _ = self.settings
        for index, tranche in enumerate(self.outside):
            filing, payment = refund_deadlines(tranche, None, filing_days, payment_days)
            values = tranche | {"filing_due": filing, "planned_payment_date": payment}
            for column, key in enumerate(TRANCHE_GRID_FIELDS):
                value = values.get(key)
                item = QTableWidgetItem()
                if key in TRANCHE_FLAGS:
                    date_field = REFUND_STATUS_DATES.get(key)
                    if date_field and value and not tranche[date_field]:
                        item.setText("Brak daty")
                    else:
                        item.setText("Tak" if (tranche[date_field] if date_field else value) else "Nie")
                else:
                    self.populate(item, key, value)
                if key == "amount_grosze" and tranche["paid"]:
                    item.setToolTip(f"Kwota zapisana jako zapłacona: {format_amount(paid_refund_amount(tranche))} zł.")
                table.setItem(index, column, item)
        table.resizeColumnsToContents()
        layout.addWidget(table)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText("Zamknij")
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()
        dialog.deleteLater()

    @staticmethod
    def populate(item, key, value):
        if key in TRANCHE_FLAGS:
            item.setCheckState(CHECK if value else UNCHECK)
        elif key == "amount_grosze":
            item.setText(amount_text(value))
        elif isinstance(value, date):
            item.setText(f"{value:%d.%m.%Y}")
        elif value:
            pattern, shown = ("%Y-%m", "%m.%Y") if key == "refund_month" else ("%Y-%m-%d", "%d.%m.%Y")
            item.setText(datetime.strptime(value, pattern).strftime(shown))
        else:
            item.setText("")

    def commit(self, item):
        position = self.positions[item.row()]
        key = TRANCHE_GRID_FIELDS[item.column()]
        if key in TRANCHE_DERIVED:
            return
        text = item.text().strip()
        current = self.rows.setdefault(position, {})
        try:
            if key in TRANCHE_FLAGS:
                value = int(item.checkState() == CHECK)
                field = REFUND_STATUS_DATES.get(key)
                if field and value and not current.get(field):
                    dialog = DatePicker(self, None, title=RECEIPT_CAPTIONS[field])
                    chosen = dialog.value if dialog.exec() == QDialog.DialogCode.Accepted else None
                    dialog.deleteLater()
                    if not chosen:
                        self.render_tranches(self.settings)
                        return
                    key, value = field, chosen
            elif key == "refund_month":
                value = tranche_month(text)
            elif key == "amount_grosze":
                value = parse_amount(text) if text else None
            else:
                value = parse_payment_date(text)
            self.rows[position] = self.save(self.agreement_id, position, {key: value}, expected=current)
            self.message("")
        except (ValueError, OSError, sqlite3.Error) as error:
            self.message(str(error))
        self.render_tranches(self.settings)

    def render_tranches(self, settings):
        self.settings = settings
        filing_days, payment_days, warning_days = settings
        with QSignalBlocker(self.table):
            for position, tranche_position in enumerate(self.positions):
                tranche = self.rows.get(tranche_position, {})
                filing, payment = refund_deadlines(tranche, self.agreement_end, filing_days, payment_days)
                values = tranche | {"filing_due": filing, "planned_payment_date": payment}
                values.update(submitted=bool(tranche.get("submitted_on")), corrected=bool(tranche.get("correction_on")))
                payment_state = deadline_color_state(payment, tranche.get("paid"), warning_days)
                filing_state = deadline_color_state(filing, tranche.get("paid") or tranche.get("submitted_on")
                                                    or tranche.get("correction_on"), warning_days)
                for column, key in enumerate(TRANCHE_GRID_FIELDS):
                    item = self.table.item(position, column)
                    self.populate(item, key, values.get(key))
                    state = filing_state if key == "filing_due" and filing_state in PAYMENT_COLORS else payment_state
                    item.setBackground(deadline_brush(state))
                plan = "Pełne miesiące mają stawkę umowną. Miesiące brzegowe dzielą pozostałą część zaangażowania."
                paid = f"Kwota zapisana jako zapłacona: {format_amount(paid_refund_amount(tranche))} zł."
                self.table.item(position, 1).setToolTip(paid if tranche.get("paid") else plan if tranche.get("generated") else "")
                self.table.item(position, TRANCHE_GRID_FIELDS.index("planned_payment_date")).setToolTip(
                    "Wyliczono od daty wpływu korekty." if tranche.get("correction_on") else
                    "Wyliczono od daty wpływu wniosku." if tranche.get("submitted_on") else
                    "Wyliczono od planowanego terminu złożenia wniosku.")


class RefundSheet(QWidget):
    data_saved = Signal()

    def __init__(self, task, store):
        super().__init__()
        self.task = task
        self.store = store
        self.agreements = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        cards, self.figures = summary_cards(("Limit", "Zaangażowanie", "Zapłacono"))
        layout.addLayout(cards)
        controls = QHBoxLayout()
        clear = QPushButton("Wyczyść filtry")
        reset = QPushButton("Domyślne szerokości")
        controls.addWidget(clear)
        controls.addWidget(reset)
        controls.addWidget(QLabel("Ostrzegaj przed terminem płatności"))
        self.warning_days = QSpinBox()
        self.warning_days.setRange(0, 30)
        self.warning_days.setSuffix(" dni")
        self.warning_days.setValue(int(store.setting("payment_warning_days", "3")))
        controls.addWidget(self.warning_days)
        self.filing_days = self.deadline_control(controls, "Na wniosek", FILING_DAYS_SETTING,
                                                 "Dni kalendarzowe od końca okresu refundacji.")
        self.payment_days = self.deadline_control(controls, "Na zapłatę", PAYMENT_DAYS_SETTING,
                                                  "Dni kalendarzowe od wpływu wniosku. Do tego czasu plan jest liczony od terminu złożenia.")
        controls.addStretch()
        self.visible_count = QLabel()
        self.visible_count.setStyleSheet("color:#9BAEC3;")
        controls.addWidget(self.visible_count)
        layout.addLayout(controls)
        self.table = RefundTable()
        self.table.setAccessibleName("Arkusz Refundacje wynagrodzenia")
        self.table.setFont(QFont("Segoe UI", 10))
        self.table.setColumnCount(len(AGREEMENT_HEADERS))
        self.table.setHeaderLabels(AGREEMENT_HEADERS)
        self.table.setItemDelegate(AgreementDelegate(self.table))
        self.table.setRootIsDecorated(False)
        self.table.setExpandsOnDoubleClick(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed
                                   | QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.filter_header = FilterHeader(Qt.Orientation.Horizontal, self.table)
        self.table.setHeader(self.filter_header)
        self.table.setStyleSheet(SCHEDULE_TABLE_STYLE)
        self.load_widths()
        for column, title in enumerate(AGREEMENT_HEADERS):
            if column == TRANCHES_COLUMN:
                selector = QComboBox()
                selector.addItems(("Wszystkie", "Z zapłatą", "Do zapłaty"))
                selector.setToolTip("Pokaż umowy, które mają co najmniej jedną zapłaconą lub niezapłaconą transzę.")
                selector.currentIndexChanged.connect(self.apply_filters)
                editor = selector
            else:
                editor = QLineEdit()
                editor.setClearButtonEnabled(True)
                editor.setPlaceholderText("Od – do" if column == ENGAGEMENT_COLUMN else "Filtruj")
                editor.textChanged.connect(self.apply_filters)
            editor.setAccessibleName(f"Filtruj: {title}")
            self.filter_header.add_filter(editor)
        self.filter_header.sectionResized.connect(self.save_widths)
        self.table.setSortingEnabled(True)
        self.table.sortItems(0, Qt.SortOrder.AscendingOrder)
        layout.addWidget(self.table, 1)
        self.status = QLabel()
        self.status.setObjectName("budgetMessage")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.show_message("")
        self.plan_note = QLabel()
        self.plan_note.setWordWrap(True)
        self.plan_note.setStyleSheet("color:#9BAEC3;")
        layout.addWidget(self.plan_note)
        hint = QLabel("Podaj stawkę, początek refundacji i liczbę miesięcy. Dwuklik „Transze” otwiera plan i terminy wniosków.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#9BAEC3;")
        layout.addWidget(hint)
        self.reload()
        self.table.itemChanged.connect(self.commit_agreement)
        self.table.itemClicked.connect(lambda item, column: self.open_start(item) if column == START_COLUMN else None)
        self.table.start_requested.connect(self.open_start)
        self.table.remove_requested.connect(self.delete_agreement)
        clear.clicked.connect(self.clear_filters)
        reset.clicked.connect(self.reset_widths)
        self.warning_days.valueChanged.connect(self.set_warning_days)
        timer = QTimer(self)
        timer.timeout.connect(self.refresh_payment_colors)
        timer.start(60_000)
        QTimer.singleShot(0, self.filter_header.layout_filters)

    def deadline_control(self, controls, caption, setting, tooltip):
        controls.addWidget(QLabel(caption))
        spin = QSpinBox()
        spin.setRange(0, 365)
        spin.setSuffix(" dni")
        spin.setToolTip(tooltip)
        spin.setAccessibleName(caption)
        spin.setValue(int(self.store.setting(setting, DEFAULT_DEADLINE_DAYS)))
        controls.addWidget(spin)
        spin.valueChanged.connect(lambda value: self.set_deadline_days(setting, value))
        return spin

    def deadline_settings(self):
        return self.filing_days.value(), self.payment_days.value(), self.warning_days.value()

    def set_deadline_days(self, setting, value):
        self.store.set_setting(setting, value)
        self.refresh_payment_colors()

    def load_widths(self):
        try:
            widths = json.loads(self.store.setting(WIDTH_SETTING, "[]"))
            if not isinstance(widths, list):
                widths = []
        except (TypeError, ValueError):
            widths = []
        with QSignalBlocker(self.filter_header):
            for column, default in enumerate(DEFAULT_WIDTHS):
                width = widths[column] if column < len(widths) else default
                self.table.setColumnWidth(column, min(1200, max(50, width)) if isinstance(width, int) else default)

    def save_widths(self, *_):
        widths = [self.table.columnWidth(column) for column in range(len(AGREEMENT_HEADERS))]
        self.store.set_setting(WIDTH_SETTING, json.dumps(widths))

    def reset_widths(self):
        with QSignalBlocker(self.filter_header):
            for column, width in enumerate(DEFAULT_WIDTHS):
                self.table.setColumnWidth(column, width)
        self.filter_header.layout_filters()
        self.save_widths()

    def set_warning_days(self, value):
        self.store.set_setting("payment_warning_days", value)
        self.refresh_payment_colors()

    def refresh_payment_colors(self):
        for editor in self.table.findChildren(TrancheEditor):
            editor.render_tranches(self.deadline_settings())
        self.refresh_agreement_colors()

    def refresh_agreement_colors(self):
        filing_days, payment_days, warning_days = self.deadline_settings()
        with QSignalBlocker(self.table):
            for index in range(self.table.topLevelItemCount()):
                item = self.table.topLevelItem(index)
                agreement = self.agreements.get(item.data(0, DATA_ROLE).get("id"))
                if agreement is None:
                    continue
                states = []
                for tranche in split_refund_tranches(agreement)[0]:
                    _, payment = refund_deadlines(tranche, agreement["ends_on"], filing_days, payment_days)
                    states.append(deadline_color_state(payment, tranche["paid"], warning_days))
                state = max(states, key=lambda value: ALERT_PRIORITY.get(value, 0), default="")
                brush = deadline_brush(state)
                for column in range(self.table.columnCount()):
                    item.setBackground(column, brush)
                button = self.table.itemWidget(item, TRANCHES_COLUMN)
                if button:
                    color = PAYMENT_COLORS.get(state)
                    button.setStyleSheet(f"background-color:{color};" if color else "")

    def clear_filters(self):
        for _, editor in self.filter_header.filter_widgets:
            with QSignalBlocker(editor):
                if isinstance(editor, QLineEdit):
                    editor.clear()
                else:
                    editor.setCurrentIndex(0)
        self.apply_filters()

    def apply_filters(self, *_):
        editors = [widget for _, widget in self.filter_header.filter_widgets]
        fragments = {column: editors[column].text().strip().casefold() for column in range(TRANCHES_COLUMN)
                     if column != ENGAGEMENT_COLUMN}
        amount_filter = editors[ENGAGEMENT_COLUMN]
        bounds = re.split(r"\s*(?:–|—|-|\.\.)\s*", amount_filter.text().strip(), maxsplit=1)
        bounds += [""] * (2 - len(bounds))
        try:
            low, high = (parse_amount(value) if value else None for value in bounds)
            amount_filter.setToolTip("Podaj zakres kwot, np. 1 000,00 – 2 000,00.")
        except ValueError as error:
            low = high = None
            amount_filter.setToolTip(str(error))
        payment = editors[TRANCHES_COLUMN].currentIndex()
        visible = 0
        for row in range(self.table.topLevelItemCount()):
            item = self.table.topLevelItem(row)
            agreement = self.agreements.get(item.data(0, DATA_ROLE).get("id"))
            if agreement is None:
                continue
            amount = agreement.get("amount_grosze")
            matches_text = all(fragment in item.text(column).casefold() for column, fragment in fragments.items())
            matches_amount = ((low is None or amount is not None and amount >= low)
                              and (high is None or amount is not None and amount <= high))
            matches_payment = not payment or any(bool(tranche["paid"]) == (payment == 1)
                                                  for tranche in split_refund_tranches(agreement)[0])
            matches = matches_text and matches_amount and matches_payment
            item.setHidden(not matches)
            visible += int(matches)
        self.visible_count.setText(f"Pozycje pasujące do filtrów: {visible} z {len(self.agreements)}")

    def show_message(self, message):
        self.status.setText(message)
        self.status.setVisible(bool(message))

    def reload(self):
        with QSignalBlocker(self.table):
            self.table.clear()
            rows = self.store.refund_rows(self.task["id"])
            for number, row in enumerate(rows, 1):
                item = AgreementItem(self.table)
                item.setText(0, str(number))
                self.fill_agreement(item, row)
                self.add_tranches_button(item)
            self.fill_agreement(AgreementItem(self.table), {})
        self.refresh_total(rows)

    def fill_agreement(self, item, row):
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
        item.setData(0, DATA_ROLE, row)
        item.setTextAlignment(0, Qt.AlignmentFlag.AlignCenter)
        for column, key in enumerate(AGREEMENT_FIELDS, 1):
            value = row.get(key)
            if key in ("amount_grosze", "monthly_rate_grosze"):
                text = amount_text(value)
                item.setTextAlignment(column, ALIGN_RIGHT)
            elif key == "starts_on":
                text = f"{date.fromisoformat(value):%d.%m.%Y}" if value else ""
            elif key == "refund_months":
                text = str(value) if value is not None else ""
                item.setTextAlignment(column, Qt.AlignmentFlag.AlignCenter)
            else:
                text = value or ""
            item.setText(column, text)
        item.setToolTip(START_COLUMN, display_refund_period(row) or "Kliknij, aby wybrać datę rozpoczęcia refundacji.")
        item.setToolTip(RATE_COLUMN, "Wpisz indywidualną miesięczną stawkę z umowy w złotych.")

    def open_start(self, item):
        if item.parent() is not None:
            return
        row = item.data(0, DATA_ROLE) or {}
        dialog = DatePicker(self, row.get("starts_on"), title="Początek refundacji")
        if dialog.exec() == QDialog.DialogCode.Accepted:
            if dialog.value != row.get("starts_on"):
                self.save_agreement(item, {"starts_on": dialog.value})
        dialog.deleteLater()

    def add_tranches_button(self, item):
        button = TranchesButton("Transze ▸")
        button.setToolTip("Kliknij dwukrotnie albo naciśnij Enter, aby rozwinąć lub zwinąć transze.")
        button.toggle_requested.connect(lambda: self.toggle_tranches(item, button))
        button.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        button.customContextMenuRequested.connect(
            lambda point: self.table.agreement_menu(item, button.mapToGlobal(point)))
        self.table.setItemWidget(item, TRANCHES_COLUMN, button)

    def delete_agreement(self, item):
        agreement = item.data(0, DATA_ROLE)
        if not confirm_agreement_deletion(self, agreement, "transze, w tym pozycje historyczne"):
            return
        try:
            self.store.delete_agreement(self.task["id"], agreement["id"], "refunds")
            self.reload()
            self.data_saved.emit()
            self.show_message("Usunięto umowę i jej transze.")
        except (ValueError, OSError, sqlite3.Error) as error:
            self.show_message(str(error))

    def toggle_tranches(self, item, button):
        if not item.childCount():
            with QSignalBlocker(self.table):
                child = QTreeWidgetItem(item)
                child.setFirstColumnSpanned(True)
                child.setFlags(Qt.ItemFlag.ItemIsEnabled)
                agreement = self.agreements[item.data(0, DATA_ROLE)["id"]]
                panel = TrancheEditor(agreement, self.save_tranche, self.show_message,
                                      lambda height: child.setSizeHint(0, QSize(0, height)), self.deadline_settings())
                self.table.setItemWidget(child, 0, panel)
        expanded = not item.isExpanded()
        item.setExpanded(expanded)
        button.setText("Transze ▾" if expanded else "Transze ▸")
        if expanded:
            self.table.scrollToItem(item)

    def save_tranche(self, agreement_id, position, changes, *, expected):
        saved = self.store.save_refund_tranche(self.task["id"], agreement_id, position, changes, expected=expected)
        self.refresh_total(self.store.refund_rows(self.task["id"]))
        self.data_saved.emit()
        return saved

    def commit_agreement(self, item, column):
        if item.parent() is not None or not 1 <= column < TRANCHES_COLUMN:
            return
        row = item.data(0, DATA_ROLE)
        key = AGREEMENT_FIELDS[column - 1]
        text = item.text(column).strip()
        try:
            if key == "amount_grosze":
                value = row.get(key)
            elif key == "monthly_rate_grosze":
                value = parse_amount(text) if text else None
            elif key == "refund_months":
                if text and (not text.isdecimal() or not REFUND_MONTHS_MIN <= int(text) <= REFUND_MONTHS_MAX):
                    raise ValueError(f"Wpisz liczbę miesięcy od {REFUND_MONTHS_MIN} do {REFUND_MONTHS_MAX}.")
                value = int(text) if text else None
            elif key == "starts_on":
                value = parse_payment_date(text)
            else:
                value = text
            if value != row.get(key, "" if key in ("contract", "beneficiary", "participant") else None):
                self.save_agreement(item, {key: value})
            else:
                with QSignalBlocker(self.table):
                    self.fill_agreement(item, row)
        except ValueError as error:
            self.show_message(str(error))
            with QSignalBlocker(self.table):
                self.fill_agreement(item, row)

    def save_agreement(self, item, changes):
        row = item.data(0, DATA_ROLE) or {}
        try:
            agreement_id, = self.store.apply_refund_edits(self.task["id"], [(row.get("id"), changes)])
            rows = self.store.refund_rows(self.task["id"])
            saved = next(agreement for agreement in rows if agreement["id"] == agreement_id)
            with QSignalBlocker(self.table):
                if "id" not in row:
                    item.setText(0, str(len(self.agreements) + 1))
                    self.add_tranches_button(item)
                    self.fill_agreement(AgreementItem(self.table), {})
                self.fill_agreement(item, saved)
            if item.childCount() and any(key in changes for key in REFUND_PLAN_FIELDS):
                panel = self.table.itemWidget(item.child(0), 0)
                panel.load_agreement(saved)
            self.refresh_total(rows)
            self.data_saved.emit()
            self.show_message("")
        except (ValueError, OSError, sqlite3.Error) as error:
            self.show_message(str(error))
            with QSignalBlocker(self.table):
                self.fill_agreement(item, row)

    def refresh_total(self, rows):
        self.agreements = {row["id"]: row for row in rows}
        amount = sum(row["amount_grosze"] or 0 for row in rows)
        active_by_agreement = {row["id"]: split_refund_tranches(row) for row in rows}
        paid = sum(paid_refund_amount(tranche) for active, _ in active_by_agreement.values() for tranche in active)
        for label, value in zip(self.figures, (self.task["limit_grosze"], amount, paid)):
            label.setText(f"{format_amount(value)} zł")
        notes = []
        incomplete = sum(row["monthly_rate_grosze"] is None or not row["refund_months"] or not row["starts_on"]
                         for row in rows)
        if incomplete:
            notes.append(f"Umowy wymagające uzupełnienia stawki, daty lub liczby miesięcy: {incomplete}.")
        complete = [row for row in rows if row["monthly_rate_grosze"] and row["starts_on"] and row["ends_on"]]
        differences = [sum(tranche["amount_grosze"] or 0 for tranche in active_by_agreement[row["id"]][0])
                       - row["amount_grosze"] for row in complete]
        difference = sum(differences)
        difference_count = sum(value != 0 for value in differences)
        if difference_count:
            notes.append(f"Plan transz różni się od zaangażowania w {difference_count} umowach. "
                         f"Łączna różnica: {format_amount(difference)} zł.")
        changed_paid = sum(tranche["paid"] and paid_refund_amount(tranche) != (tranche["amount_grosze"] or 0)
                           for active, _ in active_by_agreement.values() for tranche in active)
        if changed_paid:
            notes.append(f"Zapłacone transze z kwotą inną niż aktualny plan: {changed_paid}.")
        unknown = {year for row in complete for year in missing_wage_years(
            date.fromisoformat(row["starts_on"]), date.fromisoformat(row["ends_on"]))}
        if unknown:
            notes.append("Brak zatwierdzonej kwoty minimalnego wynagrodzenia dla lat: " +
                         ", ".join(str(year) for year in sorted(unknown)) + ".")
        self.plan_note.setText(" ".join(notes))
        self.plan_note.setVisible(bool(notes))
        self.apply_filters()
        self.refresh_agreement_colors()

    def report_data(self):
        agreements = self.store.refund_rows(self.task["id"])
        active_by_agreement = {row["id"]: split_refund_tranches(row)[0] for row in agreements}
        items = []
        filing_days, payment_days, _ = self.deadline_settings()
        for number, agreement in enumerate(agreements, 1):
            fields = (display_refund_period(agreement) if key == "starts_on" else agreement[key]
                      for key in AGREEMENT_FIELDS)
            items.append((number, *fields, *(None,) * (len(TRANCHE_GRID_FIELDS) + 1)))
            for tranche in active_by_agreement[agreement["id"]]:
                month = tranche["refund_month"]
                filing, payment = refund_deadlines(tranche, agreement["ends_on"], filing_days, payment_days)
                received = date.fromisoformat(tranche["submitted_on"]) if tranche["submitted_on"] else None
                correction = date.fromisoformat(tranche["correction_on"]) if tranche["correction_on"] else None
                items.append((None, agreement["contract"], *(None,) * (len(AGREEMENT_FIELDS) - 1),
                              datetime.strptime(month, "%Y-%m").strftime("%m.%Y") if month else "",
                              tranche["amount_grosze"], filing, received, correction, payment,
                              *("Tak" if tranche[REFUND_STATUS_DATES.get(key, key)] else "Nie" for key in TRANCHE_FLAGS),
                              paid_refund_amount(tranche) if tranche["paid"] else None))
        agreement_total = sum(agreement["amount_grosze"] or 0 for agreement in agreements)
        tranche_total = sum(tranche["amount_grosze"] or 0 for active in active_by_agreement.values() for tranche in active)
        totals = [None] * len(REPORT_COLUMNS)
        totals[1] = "RAZEM"
        totals[ENGAGEMENT_COLUMN] = agreement_total
        totals[len(AGREEMENT_FIELDS) + 2] = tranche_total
        totals[-1] = sum(paid_refund_amount(tranche) for active in active_by_agreement.values() for tranche in active)
        return REPORT_COLUMNS, tuple(items), tuple(totals), (("Limit", self.task["limit_grosze"]),)
