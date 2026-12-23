"""Zestawienie i widok zadania w module Angażowanie środków."""

from datetime import date, datetime
from pathlib import Path
import json
import sqlite3

from PySide6.QtCore import QEasingCurve, QEvent, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QActionGroup, QColor, QFont, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHeaderView,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox, QPushButton,
    QSpinBox, QStackedLayout, QStyle, QToolButton, QVBoxLayout, QWidget,
)

from .app_profile import data_directory
from .funds_grid import (
    COLUMNS, DIFFERENCES, LEDGER, LIMIT, NAME, POSITION, UPDATED, FundsDelegate, FundsModel, FundsSort, FundsTable,
)
from .funds_store import FundsStore, MONITOR_LAYOUTS, monitor_layout
from .refund_sheet import RefundSheet
from .stipend_sheet import StipendSheet
from .stipend_schedule import INTERNSHIP_LAYOUT, TRAINING_LAYOUT
from .report_export import ReportColumn, TableReport, export_report_file, format_amount
from .screenshot_capture import CaptureAdapter, CaptureRecord, capture_from_clipboard
from .training_sheet import TrainingSheet, parse_paid, parse_payment_date, parse_term, summary_cards
from .ocr_training import training_rows

TASK_SHEETS = {"invoices": TrainingSheet, "refunds": RefundSheet,
               INTERNSHIP_LAYOUT: StipendSheet, TRAINING_LAYOUT: StipendSheet}
REPORT_COLUMNS = tuple(
    ReportColumn(title.replace("\n", " "), width, LIMIT <= index < UPDATED, index in DIFFERENCES)
    for index, (title, width) in enumerate(zip(COLUMNS, (7, 15, 35, 14, 18, 19, 19, 20, 17, 15)))
)
IMPORT_REPORT_COLUMNS = (ReportColumn("Identyfikator", 20), ReportColumn("Opis", 48),
                         ReportColumn("Kwota", 20, True))
FUNDS_STYLE = """
    QDialog { background:#0B111C; }
    QCheckBox, QRadioButton { color:#E8EEF5; }
    QCalendarWidget QToolButton { background:#192537; color:#E8EEF5; }
    QPushButton { background:#192537; color:#E8EEF5; padding:6px 10px;
                  border:1px solid #29394D; border-radius:6px; }
    QPushButton:hover { background:#20334C; }
    QPushButton:focus { border-color:#3984DD; }
    QPushButton:disabled { color:#9BAEC3; background:#151F2E; }
    QLineEdit, QComboBox, QSpinBox {
        background:#111A28; color:#E8EEF5; padding:4px; border:1px solid #40556F; border-radius:5px;
    }
    QSpinBox { padding-right:19px; }
    QSpinBox::up-button, QSpinBox::down-button {
        subcontrol-origin:border; subcontrol-position:right; width:17px;
        background:#29394D; border-left:1px solid #40556F;
    }
    QSpinBox::up-button { subcontrol-position:right top; height:12px; }
    QSpinBox::down-button { subcontrol-position:right bottom; height:12px; }
    QSpinBox::up-button:hover, QSpinBox::down-button:hover { background:#20334C; }
    QTableView QLineEdit { padding:2px; border:1px solid #40556F; }
    QComboBox QAbstractItemView {
        background:#151F2E; color:#E8EEF5; selection-background-color:#3984DD;
    }
    QTableView {
        background:#151F2E; alternate-background-color:#182536;
        color:#E8EEF5; gridline-color:#29394D; selection-background-color:#27476B;
        selection-color:#E8EEF5; border:1px solid #29394D;
    }
    QTableView::item:selected { background:#27476B; color:#E8EEF5; }
    QTableView::item:focus { border:1px solid #3984DD; }
    QHeaderView { background:#151F2E; }
    QTableCornerButton::section { background:#151F2E; border:0; }
    QHeaderView::section {
        background:#192537; color:#E8EEF5; border:0; border-right:1px solid #29394D;
        border-bottom:1px solid #29394D; padding:3px;
    }
    QLabel#budgetMessage { color:#F0B467; }
"""


def plain_label(text=""):
    label = QLabel()
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setText(text)
    return label


def database_path():
    return data_directory() / "funds.sqlite3"


def export_button(parent, label, extension, action):
    fallback = (QStyle.StandardPixmap.SP_FileDialogDetailedView if extension == "xlsx"
                else QStyle.StandardPixmap.SP_FileIcon)
    icon_name = "x-office-spreadsheet" if extension == "xlsx" else "application-pdf"
    icon = QIcon.fromTheme(icon_name, parent.style().standardIcon(fallback))
    button = QPushButton(icon, label)
    button.setToolTip(f"Eksportuj zestawienie do pliku {extension.upper()}")
    button.clicked.connect(lambda: action(extension))
    return button


class OfficeTile(QToolButton):
    """Kompaktowy kafelek narzędziowy z lokalną ikoną wektorową."""
    def __init__(self, label, icon_name, callback, *, accent="#3984DD"):
        super().__init__()
        self.accent = QColor(accent)
        self.setText(label)
        icon_path = Path(__file__).parent / "assets" / "icons" / f"{icon_name}.svg"
        self.setIcon(QIcon(str(icon_path)))
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.setIconSize(QSize(26, 26))
        self.setFixedSize(96, 70)
        self.setAccessibleName(label)
        self.setToolTip(label)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet(f"""
            QToolButton {{ background:#192537; color:#E8EEF5; border:1px solid #29394D;
                border-radius:7px; padding:3px; font: 10pt 'Segoe UI'; }}
            QToolButton:hover {{ border:1px solid {accent}; }}
            QToolButton:pressed {{ background:#24466D; border:2px solid #9BAEC3; padding-top:5px; }}
            QToolButton:focus {{ border:2px solid #3984DD; }}
        """)
        self.anim = QVariantAnimation(self)
        self.anim.setDuration(145)
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.anim.valueChanged.connect(self._set_icon_size)
        self.clicked.connect(lambda checked=False: callback())

    def _set_icon_size(self, value):
        size = round(float(value))
        self.setIconSize(QSize(size, size))
        progress = max(0.0, min(1.0, (float(value) - 26) / 2))
        base, hover = QColor("#192537"), QColor("#20334C")
        color = QColor(round(base.red() + (hover.red()-base.red())*progress),
                       round(base.green() + (hover.green()-base.green())*progress),
                       round(base.blue() + (hover.blue()-base.blue())*progress))
        border_base = QColor("#29394D")
        border = QColor(round(border_base.red() + (self.accent.red()-border_base.red())*progress),
                        round(border_base.green() + (self.accent.green()-border_base.green())*progress),
                        round(border_base.blue() + (self.accent.blue()-border_base.blue())*progress))
        self.setStyleSheet(f"""
            QToolButton {{ background:{color.name()}; color:#E8EEF5; border:1px solid {border.name()};
                border-radius:5px; padding:3px; font:10pt 'Segoe UI'; }}
            QToolButton:pressed {{ background:#24466D; border:2px solid #9BAEC3; padding-top:5px; }}
            QToolButton:focus {{ border:2px solid #3984DD; }}
        """)

    def _animate_icon(self, end):
        self.anim.stop()
        self.anim.setStartValue(self.iconSize().width())
        self.anim.setEndValue(end)
        self.anim.start()

    def enterEvent(self, event):
        self._animate_icon(28)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._animate_icon(26)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        self._animate_icon(24)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self._animate_icon(28 if self.underMouse() else 26)


def export_report(parent, extension, report, filename):
    return export_report_file(parent, report, extension, filename)


def screenshot_buttons(parent, toolbar):
    buttons = (OfficeTile("Wklej dane", "paste", lambda: parent.capture(False)),
               OfficeTile("Porównaj dane", "compare", lambda: parent.capture(True)))
    for button in buttons:
        toolbar.addWidget(button)
    return buttons


def capture_records(rows, reference, description, amount, participant=None):
    return [CaptureRecord(row["id"], row[reference], row[description],
                          row.get(amount) if isinstance(row, dict) else row[amount],
                          row[participant] if participant else "") for row in rows]


def imported_fields(values, reference, description, amount):
    return [(record.id if record else None, {
        reference: value.reference or (record.reference if record else ""),
        description: value.label or (record.label if record else ""),
        amount: value.amount,
    }) for record, value in values]


def expense_date(value):
    return datetime.fromisoformat(value).date() if value else None


class FundsDetail(QWidget):
    return_requested = Signal()
    data_saved = Signal()

    def __init__(self, task, source, store, rename):
        super().__init__()
        self.task = task
        self.source = source
        self.store = store
        self.rename = rename
        self.monitor_layout = monitor_layout(task)
        self.setStyleSheet(FUNDS_STYLE)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        toolbar = QHBoxLayout()
        back = OfficeTile("Powrót", "back", self.return_requested.emit)
        toolbar.addWidget(back)
        toolbar.addStretch()
        screenshot_buttons(self, toolbar)
        self.excel_button = OfficeTile("Raport Excel", "excel", lambda: self.export("xlsx"), accent="#78c59b")
        self.pdf_button = OfficeTile("Raport PDF", "pdf", lambda: self.export("pdf"), accent="#e98b8b")
        toolbar.addWidget(self.excel_button)
        toolbar.addWidget(self.pdf_button)
        layout.addLayout(toolbar)
        self.title = plain_label(task["name"])
        self.title.setWordWrap(True)
        self.title.setToolTip("Kliknij dwukrotnie, aby edytować nazwę zadania.")
        self.title.setStyleSheet("font-size:26px;font-weight:500;color:#E8EEF5;")
        self.title_editor = QLineEdit()
        self.title_editor.setAccessibleName("Nazwa zadania")
        self.title_editor.setStyleSheet("font-size:24px;")
        self.title_editor.installEventFilter(self)
        self.title.installEventFilter(self)
        self.title_editor.editingFinished.connect(self.commit_title)
        self.title_stack = QStackedLayout()
        self.title_stack.addWidget(self.title)
        self.title_stack.addWidget(self.title_editor)
        layout.addLayout(self.title_stack)

        meta = QHBoxLayout()
        meta.setSpacing(18)
        for caption, value in (
            ("Kod zadania", task["code"] or "—"), ("Rok budżetowy", str(task["year"])),
            ("Źródło finansowania", source), ("Układ monitorowania", MONITOR_LAYOUTS[self.monitor_layout]),
        ):
            label = plain_label(f"{caption}  {value}")
            label.setWordWrap(True)
            label.setStyleSheet("color:#9BAEC3;")
            meta.addWidget(label, 2 if caption == "Źródło finansowania" else 1)
        layout.addLayout(meta)
        self.status = plain_label()
        self.status.setObjectName("budgetMessage")
        self.status.setWordWrap(True)
        self.status.hide()
        layout.addWidget(self.status)
        factory = TASK_SHEETS.get(self.monitor_layout)
        self.sheet = factory(task, store) if factory else None
        if self.sheet is not None:
            self.sheet.data_saved.connect(self.data_saved)
        else:
            cards, self.figures = summary_cards(("Limit", "Kwota zapisanych pozycji"))
            layout.addLayout(cards)
            self.refresh_capture_totals()
            if self.monitor_layout != "none":
                waiting = plain_label(f"Układ „{MONITOR_LAYOUTS[self.monitor_layout]}” jest w przygotowaniu.")
                layout.addWidget(waiting)
        layout.addWidget(self.sheet if self.sheet is not None else QWidget(), 1)

    def refresh_capture_totals(self):
        try:
            rows = self.store.screenshot_rows(self.task["id"])
        except (OSError, sqlite3.Error) as error:
            self.status.setText(str(error))
            self.status.show()
            return
        total = sum(row["amount_grosze"] for row in rows)
        if self.sheet is not None:
            self.status.setText(f"Zapisane pozycje OCR poza harmonogramem: {len(rows)}.")
            self.status.setVisible(bool(rows))
            return
        for label, amount in zip(self.figures, (self.task["limit_grosze"], total)):
            label.setText(f"{format_amount(amount)} zł")

    def eventFilter(self, watched, event):
        if watched is self.title and event.type() == QEvent.Type.MouseButtonDblClick:
            if event.button() == Qt.MouseButton.LeftButton:
                self.title_editor.setText(self.title.text())
                self.title_stack.setCurrentWidget(self.title_editor)
                self.title_editor.setFocus()
                self.title_editor.selectAll()
                return True
        if watched is self.title_editor and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.title_stack.setCurrentWidget(self.title)
                self.status.hide()
                return True
        return super().eventFilter(watched, event)

    def commit_title(self):
        if self.title_stack.currentWidget() is not self.title_editor:
            return
        value = self.title_editor.text().strip()
        if not value:
            self.status.setText("Wpisz nazwę zadania.")
            self.status.show()
            return
        try:
            if value != self.title.text():
                self.rename(self.task["id"], value)
                self.title.setText(value)
        except (ValueError, OSError, sqlite3.Error) as error:
            self.status.setText(str(error))
            self.status.show()
            return
        self.status.hide()
        self.title_stack.setCurrentWidget(self.title)

    def report(self):
        metadata = (
            ("Nazwa zadania", self.title.text()),
            ("Kod zadania", self.task["code"] or "—"),
            ("Rok budżetowy", str(self.task["year"])),
            ("Źródło finansowania", self.source),
            ("Układ monitorowania", MONITOR_LAYOUTS[self.monitor_layout]),
        )
        if self.sheet is None:
            rows = self.store.screenshot_rows(self.task["id"])
            if rows:
                total = sum(row["amount_grosze"] for row in rows)
                data = (IMPORT_REPORT_COLUMNS, tuple((row["reference"], row["label"], row["amount_grosze"])
                                                     for row in rows),
                        ("", "RAZEM", total), (("Limit", self.task["limit_grosze"]),))
            else:
                data = (), (), (), (("Limit", self.task["limit_grosze"]),)
        else:
            data = self.sheet.report_data()
        return TableReport("Arkusz szczegółowy zadania", metadata, *data)

    def export(self, extension):
        try:
            report = self.report()
        except (OSError, sqlite3.Error) as error:
            QMessageBox.warning(self, "Błąd eksportu", str(error))
            return
        export_report(self, extension, report, f"arkusz-zadania-{self.task['year']}")

    def capture(self, compare):
        task_id = self.task["id"]
        if self.monitor_layout == "invoices":
            def save(key, values):
                updates = imported_fields(values, "contract", "title", key)
                for (_, changes), (_, value) in zip(updates, values):
                    extra = dict(value.extra)
                    for field in ("participant",):
                        if field in extra:
                            changes[field] = extra[field]
                    if "term" in extra:
                        changes["starts_on"], changes["ends_on"] = parse_term(extra["term"])
                    if "paid" in extra:
                        changes["paid"] = parse_paid(extra["paid"])
                    if "payment_date" in extra:
                        changes["planned_payment_date"] = parse_payment_date(extra["payment_date"])
                self.sheet.model.update_rows(self.sheet.save(updates))
                self.sheet.model.finish_edit()

            adapter = CaptureAdapter(
                "Nr umowy", "Nazwa szkolenia", (("Kwota pozycji", "amount_grosze"),),
                lambda key: capture_records(self.store.training_rows(task_id), "contract", "title", key, "participant"),
                save, parser=training_rows,
                extra_columns=(("term", "Termin szkolenia"), ("participant", "Uczestnik"),
                               ("payment_date", "Planowana data zapłaty"), ("paid", "Zapłacono")),
                tab_name=self.title.text(), source_name=self.source, year=str(self.task["year"]),
            )
        elif self.monitor_layout == "refunds":
            def save_refunds(key, values):
                updates = imported_fields(values, "contract", "beneficiary", key)
                for (_, changes), (record, value) in zip(updates, values):
                    extra = dict(value.extra)
                    if extra.get("participant"):
                        changes["participant"] = extra["participant"]
                    if extra.get("starts_on"):
                        changes["starts_on"] = parse_payment_date(extra["starts_on"])
                    if extra.get("refund_months"):
                        changes["refund_months"] = int(extra["refund_months"])
                    if record is not None and value.amount is None:
                        changes.pop(key, None)
                self.store.apply_refund_edits(task_id, updates)
                self.sheet.reload()
                self.sheet.data_saved.emit()

            adapter = CaptureAdapter(
                "Nr umowy", "Nazwa beneficjenta", (("Stawka refundacji", "monthly_rate_grosze"),),
                lambda key: capture_records(self.store.refund_rows(task_id), "contract", "beneficiary", key, "participant"),
                save_refunds, extra_columns=(("starts_on", "Początek refundacji"), ("refund_months", "Miesiące"),
                                             ("participant", "Uczestnik")),
                tab_name=self.title.text(), source_name=self.source, year=str(self.task["year"]),
            )
        else:
            def save_generic(key, values):
                self.store.apply_screenshot_edits(task_id, imported_fields(values, "reference", "label", key))
                self.refresh_capture_totals()
                self.data_saved.emit()

            adapter = CaptureAdapter(
                "Identyfikator", "Opis", (("Kwota pozycji ze zrzutu", "amount_grosze"),),
                lambda key: capture_records(self.store.screenshot_rows(task_id), "reference", "label", key),
                save_generic,
                tab_name=self.title.text(), source_name=self.source, year=str(self.task["year"]),
            )
        capture_from_clipboard(self, adapter, compare=compare)


class SummaryDelegate(FundsDelegate):
    expense_columns = (LEDGER,)


class FundsPage(QWidget):
    detail_requested = Signal(object)

    def __init__(self, parent=None, *, path=None):
        super().__init__(parent)
        self.path = database_path() if path is None else path
        self.store = None
        self.sheet_position = None
        self.setStyleSheet(FUNDS_STYLE)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        filters = QHBoxLayout()
        year_label = QLabel("&Rok budżetowy")
        self.year = QSpinBox()
        self.year.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.year.setMinimumWidth(66)
        self.year.setToolTip("Wpisz rok lub zmień go strzałkami.")
        self.year.setRange(1900, 9999)
        self.year.setValue(date.today().year)
        self.year.setKeyboardTracking(False)
        year_label.setBuddy(self.year)
        source_label = QLabel("Źró&dło finansowania")
        self.sources = QComboBox()
        source_label.setBuddy(self.sources)
        self.sources.setMinimumContentsLength(12)
        self.sources.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.add_source_button = QPushButton("Dodaj źródło")
        self.add_task_button = QPushButton("Dodaj zadanie")
        self.reset_widths_button = QPushButton("Domyślne szerokości")
        for widget in (year_label, self.year, source_label, self.sources, self.add_source_button):
            filters.addWidget(widget)
        filters.addWidget(self.add_task_button)
        filters.addWidget(self.reset_widths_button)
        filters.addStretch()
        self.excel_button = export_button(self, "Raport Excel", "xlsx", self.export)
        self.pdf_button = export_button(self, "Raport PDF", "pdf", self.export)
        filters.addWidget(self.excel_button)
        filters.addWidget(self.pdf_button)
        layout.addLayout(filters)

        self.model = FundsModel(self.save, self)
        self.proxy = FundsSort(self)
        self.proxy.setSourceModel(self.model)
        self.table = FundsTable()
        self.table.restricted_name_column = NAME
        self.table.setModel(self.proxy)
        self.table.setItemDelegate(SummaryDelegate(self.table))
        self.table.setAccessibleName("Arkusz zadań budżetowych")
        self.table.setFont(QFont("Segoe UI", 10))
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed
                                   | QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(36)
        header = self.table.horizontalHeader()
        header.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter)
        header.setFixedHeight(42)
        header.setMinimumSectionSize(49)
        self.default_column_widths = (55, 110, 230, 120, 140, 155, 155, 155, 145, 145)
        for column, width in enumerate(self.default_column_widths):
            self.table.setColumnWidth(column, width)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        header.sectionResized.connect(self.save_column_widths)
        self.reset_widths_button.clicked.connect(self.reset_column_widths)
        self.table.setSortingEnabled(True)
        self.table.sortByColumn(POSITION, Qt.SortOrder.AscendingOrder)
        layout.addWidget(self.table, 1)
        self.status = plain_label()
        self.status.setObjectName("budgetMessage")
        self.status.setWordWrap(True)
        self.status.hide()
        layout.addWidget(self.status)
        hint = plain_label("Dwuklik otwiera szczegóły. Prawy przycisk umożliwia wybór układu monitorowania. "
                           "Nowe zadanie dodasz w pustym wierszu.")
        hint.setStyleSheet("color:#9BAEC3;")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.year.valueChanged.connect(self.refresh)
        self.sources.currentIndexChanged.connect(self.refresh)
        self.sources.currentTextChanged.connect(self.sources.setToolTip)
        self.add_source_button.clicked.connect(self.add_source)
        self.add_task_button.clicked.connect(self.start_new_task)
        self.table.doubleClicked.connect(self.open_task)
        self.table.customContextMenuRequested.connect(self.context_menu)
        self.model.message.connect(self.show_message)
        self.model.position_changed.connect(
            lambda: self.table.sortByColumn(POSITION, Qt.SortOrder.AscendingOrder)
        )
        self.enable_actions(False)

    def show_message(self, message):
        self.status.setText(message)
        self.status.setVisible(bool(message))

    def enable_actions(self, enabled):
        for button in (self.add_source_button, self.add_task_button, self.reset_widths_button, self.excel_button,
                       self.pdf_button):
            button.setEnabled(enabled)

    def activate(self):
        if self.store is None:
            try:
                self.store = FundsStore(self.path)
                self.load_sources()
                self.load_column_widths()
            except (OSError, sqlite3.Error) as error:
                self.store = None
                self.show_message(str(error))

    def load_sources(self, source_id=None):
        sources = self.store.sources()
        self.sources.blockSignals(True)
        self.sources.clear()
        for source in sources:
            self.sources.addItem(source["name"], source["id"])
        if source_id is not None:
            self.sources.setCurrentIndex(self.sources.findData(source_id))
        self.sources.blockSignals(False)
        self.sources.setToolTip(self.sources.currentText())
        self.refresh()

    def load_column_widths(self):
        try:
            widths = json.loads(self.store.setting("table_widths_funds_summary", "[]"))
        except (TypeError, ValueError):
            widths = []
        header = self.table.horizontalHeader()
        header.blockSignals(True)
        for column, default in enumerate(self.default_column_widths):
            width = widths[column] if column < len(widths) else default
            header.resizeSection(column, max(header.minimumSectionSize(), min(int(width), 1200)))
        header.blockSignals(False)

    def save_column_widths(self, *_):
        if self.store is None:
            return
        header = self.table.horizontalHeader()
        self.store.set_setting("table_widths_funds_summary", json.dumps(
            [header.sectionSize(i) for i in range(len(COLUMNS))]))

    def reset_column_widths(self):
        header = self.table.horizontalHeader()
        header.blockSignals(True)
        for column, width in enumerate(self.default_column_widths):
            header.resizeSection(column, width)
        header.blockSignals(False)
        self.save_column_widths()

    def scope(self):
        return self.year.value(), self.sources.currentData()

    def refresh(self):
        if self.store is not None and self.sources.currentData() is not None:
            try:
                self.model.load(self.store.tasks(*self.scope()))
            except (OSError, sqlite3.Error) as error:
                self.model.beginResetModel()
                self.model.ready = False
                self.model.endResetModel()
                self.enable_actions(False)
                self.show_message(str(error))
                return
            self.enable_actions(True)
            self.show_message("")

    def save(self, edits):
        year, source = self.scope()
        return self.store.apply_edits(year, source, edits)

    def add_source(self):
        name, confirmed = QInputDialog.getText(self, "Dodaj źródło", "Nazwa źródła finansowania")
        if not confirmed:
            return
        if not name.strip():
            self.show_message("Wpisz nazwę źródła finansowania.")
            return
        year, previous_source = self.scope()
        try:
            new_source = self.store.add_source(name)
            self.store.clone_year_tasks(year, previous_source, new_source)
            self.load_sources(new_source)
        except sqlite3.IntegrityError:
            self.show_message("Źródło o tej nazwie już istnieje.")
        except (OSError, sqlite3.Error) as error:
            self.show_message(str(error))

    def task_at(self, index):
        return self.model.task(self.proxy.mapToSource(index).row())

    def open_task(self, index):
        if self.table.is_draft(index):
            self.start_new_task()
            return
        task = self.task_at(index)
        if task is None:
            return
        try:
            detail = FundsDetail(task, self.sources.currentText(), self.store, self.rename_task)
        except (OSError, sqlite3.Error) as error:
            self.show_message(str(error))
            return
        detail.data_saved.connect(self.sync_summary)
        self.sheet_position = (
            self.table.currentIndex(), self.table.horizontalScrollBar().value(),
            self.table.verticalScrollBar().value(),
        )
        self.detail_requested.emit(detail)

    def restore_position(self):
        if self.sheet_position is not None:
            index, horizontal, vertical = self.sheet_position
            self.table.setFocus()
            self.table.setCurrentIndex(index)
            self.table.horizontalScrollBar().setValue(horizontal)
            self.table.verticalScrollBar().setValue(vertical)
            self.sheet_position = None

    def context_menu(self, position):
        index = self.table.indexAt(position)
        if not index.isValid() or self.proxy.mapToSource(index).row() == len(self.model.rows):
            return
        menu = QMenu(self.table)
        if self.table.is_draft(index):
            menu.addAction("Dodaj zadanie", self.start_new_task)
            menu.exec(self.table.viewport().mapToGlobal(position))
            return
        for column, label in ((POSITION, "Edytuj liczbę porządkową"),
                              (NAME, "Edytuj nazwę zadania"), (LIMIT, "Edytuj limit")):
            target = self.proxy.index(index.row(), column)
            menu.addAction(label, lambda checked=False, cell=target: self.edit_cell(cell))
        task = self.task_at(index)
        if task is not None:
            layouts = menu.addMenu("Układ monitorowania")
            group = QActionGroup(layouts)
            current = monitor_layout(task)
            for key, title in MONITOR_LAYOUTS.items():
                action = layouts.addAction(title)
                group.addAction(action)
                action.setCheckable(True)
                action.setChecked(key == current)
                action.triggered.connect(lambda checked, layout=key: self.set_monitor_layout(task["id"], layout))
            menu.addSeparator()
            menu.addAction("Usuń zadanie…", lambda: self.delete_task(task))
        menu.exec(self.table.viewport().mapToGlobal(position))

    def delete_task(self, task):
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Usuń zadanie")
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setText(f"Usunąć zadanie „{task['name']}” z roku {task['year']}?")
        dialog.setInformativeText("Usunięte zostaną też umowy, faktury, transze i zapisana historia tego zadania. "
                                  "Tej operacji nie można cofnąć.")
        remove = dialog.addButton("Usuń zadanie", QMessageBox.ButtonRole.DestructiveRole)
        cancel = dialog.addButton("Anuluj", QMessageBox.ButtonRole.RejectRole)
        dialog.setDefaultButton(cancel)
        dialog.setEscapeButton(cancel)
        dialog.exec()
        if dialog.clickedButton() is not remove:
            return
        try:
            rows = self.store.delete_task(task["year"], task["source_id"], task["id"])
            if self.scope() == (task["year"], task["source_id"]):
                self.model.load(rows)
            self.show_message(f"Usunięto zadanie „{task['name']}”.")
        except (ValueError, OSError, sqlite3.Error) as error:
            self.show_message(str(error))

    def set_monitor_layout(self, task_id, layout):
        try:
            rows = self.save([(task_id, {"monitor_layout": layout})])
            self.model.update_rows(rows)
            self.show_message("")
        except (ValueError, OSError, sqlite3.Error) as error:
            self.show_message(str(error))

    def edit_cell(self, index):
        self.table.setCurrentIndex(index)
        self.table.edit(index)

    def start_new_task(self):
        draft = self.model.index(self.model.rowCount() - 1, NAME)
        if draft.isValid():
            index = self.proxy.mapFromSource(draft)
            self.table.scrollTo(index)
            self.table.setFocus()
            self.edit_cell(index)

    def rename_task(self, task_id, value):
        rows = self.save([(task_id, {"name": value})])
        self.model.update_rows(rows)

    def sync_summary(self):
        try:
            self.model.update_rows(self.store.summary_rows(*self.scope()))
            self.model.finish_edit()
        except (OSError, sqlite3.Error) as error:
            self.show_message(str(error))

    def report(self):
        rows = []
        for index in range(len(self.model.rows)):
            task = self.task_at(self.proxy.index(index, 0))
            values = tuple(self.model.row_value(task, col) for col in range(UPDATED))
            rows.append((*values, expense_date(task["ledger_updated_at"])))
        metadata = (
            ("Rok budżetowy", str(self.year.value())),
            ("Źródło finansowania", self.sources.currentText()),
        )
        totals = tuple(self.model.totals.get(col) for col in range(LIMIT, UPDATED))
        return TableReport("Zestawienie angażowania środków", metadata, REPORT_COLUMNS, tuple(rows),
                           ("", "", "RAZEM", *totals, None))

    def export(self, extension):
        export_report(self, extension, self.report(), f"angazowanie-srodkow-{self.year.value()}")
