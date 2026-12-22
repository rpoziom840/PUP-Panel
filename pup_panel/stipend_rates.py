"""Centralna, lokalna ewidencja zatwierdzonych stawek i ich okresów."""

from __future__ import annotations

from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation
from difflib import SequenceMatcher
from html.parser import HTMLParser
import sqlite3
import re
from statistics import median
import unicodedata

from PySide6.QtCore import Qt, QDate, QSignalBlocker, QThreadPool, Slot
from PySide6.QtGui import QBrush, QColor, QImage, QPainter
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDateEdit, QDialog, QDialogButtonBox,
    QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPushButton,
    QSplitter, QSpinBox, QStackedWidget, QTableWidget, QTableWidgetItem, QTextEdit, QVBoxLayout, QWidget,
)

from .app_profile import settings as profile_settings
from .funds import OfficeTile
from .local_ocr import OcrWorker, Word, image_words, recognize_rows, word_lines
from .official_stipend_rates import MINISTRY_RATES_URL, VERIFIED_ON
from .screenshot_capture import ScreenshotPreview, SelectionHeader
from .stipend_calculator import RATE_LABELS, RATE_UNITS, RATE_STATUSES, StipendStore

DATE_RE = re.compile(r"(?<!\d)(\d{1,2}\s*\.\s*\d{1,2}\s*\.\s*\d{4}|\d{4}\s*-\s*\d{2}\s*-\s*\d{2})(?!\d)")
NUMBER_RE = re.compile(r"(?<![\w.,-])-?\s*(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+)(?:[,.]\s*\d{1,4})?(?![\w.,])")
UNIT_RE = re.compile(r"^(?:\s|\|)*(%|z[łl]\b|pln\b|godz\.?\b)", re.I)


class _TableText(HTMLParser):
    def __init__(self):
        super().__init__(); self.rows = []; self.row = None; self.cell = None
    def handle_starttag(self, tag, attrs):
        if tag.lower() == "tr": self.row = []
        elif tag.lower() in ("td", "th") and self.row is not None: self.cell = []
    def handle_data(self, data):
        if self.cell is not None: self.cell.append(data.strip())
    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("td", "th") and self.row is not None and self.cell is not None:
            self.row.append(" ".join(part for part in self.cell if part)); self.cell = None
        elif tag == "tr" and self.row is not None:
            if self.row: self.rows.append(self.row)
            self.row = None


def _normalized_label(label):
    text = unicodedata.normalize("NFKD", label.casefold().replace("ł", "l"))
    return " ".join(re.findall(r"[a-z0-9]+", "".join(c for c in text if not unicodedata.combining(c))))


def _known_key(label):
    normalized = " " + _normalized_label(label) + " "
    if re.search(r"\bpo (?:pierwszych )?90 dniach\b", normalized):
        return "benefit_increased_after_90_grosze" if " podwyzszona " in normalized else "benefit_after_90_grosze"
    aliases = {
        "benefit_grosze": ("podstawowa kwota zasiłku", "kwota zasiłku"),
        "training_amount_grosze": ("kwota stypendium szkoleniowego",),
        "internship_amount_grosze": ("kwota stypendium stażowego",),
        "training_min_percent": ("minimalne stypendium szkoleniowe",),
        "training_min_hours": ("miesięczny próg godzin szkolenia", "próg godzin szkolenia"),
        "training_percent": ("procent stypendium szkoleniowego", "stypendium szkoleniowe"),
        "internship_percent": ("procent stypendium stażowego", "stypendium stażowe"),
        "pension_percent": ("składka emerytalna", "emerytalna"),
        "disability_percent": ("składka rentowa", "rentowa"),
        "accident_percent": ("składka wypadkowa", "wypadkowa"),
    }
    candidates = ((_normalized_label(phrase), key) for key, title in RATE_LABELS.items()
                  for phrase in (title, title.rsplit(" (", 1)[0], *aliases.get(key, ())))
    return max(((len(phrase), key) for phrase, key in candidates if f" {phrase} " in normalized),
               default=(0, None))[1]


def _parse_rate_row(raw, *, ocr=False):
    label = _normalized_label(raw)
    if not label or label in ("nazwa wartosc", "nazwa wskaznika wartosc") or (
            "nazwa wskaznika" in label and "wartosc" in label):
        return None
    key = _known_key(raw)
    before_indefinite, indefinite, _ = raw.casefold().partition("bezterminowo")
    date_matches = [re.sub(r"\s+", "", m.group()) for m in DATE_RE.finditer(before_indefinite)]
    dates = []
    for candidate in date_matches:
        try:
            dates.append(parse_iso_date(candidate))
        except ValueError:
            dates.append("")
    # Usuń numer porządkowy i liczby zapisane w nazwie, zanim odczytasz wartość.
    amounts = DATE_RE.sub(" ", before_indefinite)
    amounts = re.sub(r"^\s*\d{1,3}\.?\s*\|\s*(?=[^\W\d_])", "", amounts)
    amounts = re.sub(r"\b90\s*dni\w*", " ", amounts, flags=re.I)
    values = [(m, UNIT_RE.match(amounts[m.end():])) for m in NUMBER_RE.finditer(amounts)]
    with_unit = [entry for entry in values if entry[1]]
    choices = with_unit or values
    value, explicit = "", ""
    if len(choices) == 1:
        number, unit_match = choices[0]
        value = re.sub(r"\s+", "", number.group())
        if not ocr:
            value = value.replace(",", ".")
        if unit_match:
            token = unit_match[1].casefold()
            explicit = "%" if token == "%" else "godz." if token.startswith("godz") else "zł"
    unit = explicit or RATE_UNITS.get(key, "inne")
    return {"key": key, "value": value, "unit": unit,
            "requires_review": not explicit or unit != RATE_UNITS.get(key, unit) or "" in dates
            or len(dates) > 2 or (ocr and len(dates) < 2 and not indefinite),
            "valid_from": dates[0] if dates else "", "valid_to": dates[1] if len(dates) >= 2 else "",
            "indefinite": bool(indefinite),
            "raw": raw}


def parse_rate_ocr_records(records):
    return [row for record in records if (row := _parse_rate_row(record.text, ocr=True)) is not None]


def prepare_rate_screenshot(image):
    """Powiększ drobny tekst i przygotuj jasne tło dla ciemnych tabel."""
    width, height = image.width(), image.height()
    background = [image.pixelColor(width * x // 8, height * y // 8).lightness()
                  for x in range(1, 8) for y in range(1, 8)]
    if sum(value < 110 for value in background) > len(background) / 2:
        image = image.convertToFormat(QImage.Format.Format_RGB32)
        image.invertPixels()
    if max(width, height) < 1500:
        image = image.scaled(width * 2, height * 2, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    return image


def _rate_word_boxes(image, x_scale, y_scale=None, *, threshold=0):
    gray = image.convertToFormat(QImage.Format.Format_Grayscale8)
    samples = [gray.pixelColor(gray.width() * x // 8, gray.height() * y // 8).red()
               for x in range(1, 8) for y in range(1, 8)]
    dark = median(samples) < 110
    if threshold:
        lut = bytes(255 if (shade < threshold) == dark else 0 for shade in range(256))
    elif dark:
        lut = bytes(255 - min(255, max(0, int((shade - 35) * 1.13))) for shade in range(256))
    else:
        lut = bytes(range(256))
    pixels = gray.bits()
    pixels[:] = bytes(pixels).translate(lut)
    x_scale = min(x_scale, 3800 / gray.width())
    y_scale = min(y_scale or x_scale, 3800 / gray.height())
    width, height = max(1, round(gray.width() * x_scale)), max(1, round(gray.height() * y_scale))
    scaled = gray.scaled(width, height, Qt.AspectRatioMode.IgnoreAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    border = 20
    padded = QImage(width + border * 2, height + border * 2, QImage.Format.Format_RGB32)
    padded.fill(Qt.GlobalColor.white)
    with QPainter(padded) as painter:
        painter.drawImage(border, border, scaled)
    words, bounded = image_words(padded)
    ratio_x, ratio_y = padded.width() / bounded.width(), padded.height() / bounded.height()
    return [Word(w.text, (w.x * ratio_x - border) * gray.width() / width,
                 (w.y * ratio_y - border) * gray.height() / height,
                 w.width * ratio_x * gray.width() / width, w.height * ratio_y * gray.height() / height)
            for w in words]


def _rate_header(words):
    for line in word_lines(words)[0]:
        ordered = sorted(line, key=lambda w: w.x)
        tokens = [_normalized_label(w.text) for w in ordered]
        dates = [w for w, token in zip(ordered, tokens) if token.startswith("obowiaz")]
        if len(dates) < 2:
            continue
        fields = {}
        for field, prefixes in {"name": ("nazwa", "wskaznik"), "amount": ("warto",),
                                "unit": ("jedn",), "status": ("status", "data")}.items():
            fields[field] = next((w.x for w, token in zip(ordered, tokens) if token.startswith(prefixes)), None)
        fields.update(start=dates[0].x, end=dates[1].x)
        return fields, min(w.y for w in line), max(w.y + w.height for w in line)
    return None


def _column_ocr(image, left, right, top, bottom, passes):
    output = []
    for x_scale, y_scale, threshold in passes:
        words = _rate_word_boxes(image.copy(left, top, right - left, bottom - top), x_scale, y_scale,
                                threshold=threshold)
        output.append([(median(w.y + w.height / 2 for w in line) + top,
                        " ".join(w.text for w in sorted(line, key=lambda w: w.x)))
                       for line in word_lines(words)[0]])
    return output


def _read_rate_name(candidates):
    aliases = {
        "benefit_grosze": ("kwota zasilku", "podstawowa zasilku"),
        "benefit_after_90_grosze": ("zasilek po pierwszych 90 dniach", "zasilek po 90 dniach"),
        "training_min_hours": ("miesieczny prog godzin", "prog godzin szkolenia"),
    }
    scores = {}
    for key, label in RATE_LABELS.items():
        names = (_normalized_label(label.rsplit(" (", 1)[0]), *aliases.get(key, ()))
        scores[key] = max((SequenceMatcher(None, _normalized_label(candidate), name).ratio()
                           for candidate in candidates for name in names), default=0)
    first, second = sorted(scores, key=scores.get, reverse=True)[:2]
    return first if scores[first] >= 0.80 and scores[first] - scores[second] >= 0.07 else None


def _read_rate_date(value):
    compact = re.sub(r"\s+", "", value)
    if re.fullmatch(r"\d{8}", compact):
        compact = f"{compact[:2]}.{compact[2:4]}.{compact[4:]}"
    try:
        return parse_iso_date(compact)
    except ValueError:
        return ""


def _read_rate_amount(candidates, unit):
    values = Counter()
    for candidate in candidates:
        compact = "".join(candidate.split()).replace(",", ".")
        if not re.fullmatch(r"(?:0|[1-9]\d*)(?:\.\d{1,4})?", compact):
            continue
        if unit == "zł" and not re.fullmatch(r"\d+\.\d{2}", compact):
            continue
        if unit == "%" and Decimal(compact) > 1000:
            continue
        values[compact] += 1
    if not values:
        return ""
    best = sorted(values, key=lambda value: (values[value], "." in value), reverse=True)
    if len(best) > 1 and (values[best[0]], "." in best[0]) == (values[best[1]], "." in best[1]):
        return ""
    return best[0].replace(".", ",")


def recognize_rate_screenshot(image):
    words, bounded = image_words(prepare_rate_screenshot(image))
    ratio_x, ratio_y = image.width() / bounded.width(), image.height() / bounded.height()
    words = [Word(w.text, w.x * ratio_x, w.y * ratio_y, w.width * ratio_x, w.height * ratio_y)
             for w in words]
    header = _rate_header(words)
    if header is None:
        return parse_rate_ocr_records(recognize_rows(words))
    fields, header_top, header_bottom = header
    if any(fields[field] is None for field in ("amount", "unit")):
        top = max(0, int(header_top) - 8)
        strip = image.copy(0, top, image.width(), round(header_bottom) + 10 - top)
        refined = _rate_header(_rate_word_boxes(strip, 5))
        if refined:
            fields = {key: value if value is not None else fields[key] for key, value in refined[0].items()}
    if fields["amount"] is None or fields["unit"] is None:
        return parse_rate_ocr_records(recognize_rows([w for w in words if w.y >= header_bottom]))

    height = max(5, header_bottom - header_top)
    margin = max(8, round(height * 1.5))
    edges = [0, *(round(fields[key]) - margin for key in ("amount", "unit", "start", "end")),
             round(fields["status"]) - margin if fields["status"] and fields["status"] > fields["end"] else image.width()]
    if any(right <= left for left, right in zip(edges, edges[1:])):
        return parse_rate_ocr_records(recognize_rows([w for w in words if w.y >= header_bottom]))
    top = min(image.height() - 1, round(header_bottom + height))
    date_words = sorted((w for w in words if edges[3] <= w.x < edges[5] and w.y >= top
                         and _read_rate_date(w.text)), key=lambda w: w.y)
    gaps = [b.y - a.y for a, b in zip(date_words, date_words[1:]) if b.y - a.y > height]
    spacing = median(gaps) if gaps else height * 3
    bottom = min(image.height(), round(max(w.y + w.height for w in date_words) + max(8, spacing * 0.3))) if date_words else image.height()
    scans = [((5, 5, 0), (3, 5, 0)), ((5, 5, 0), (5, 3, 0), (4, 4, 160)), ((5, 5, 0),),
             ((3, 3, 0),), ((3, 3, 0),)]
    columns = [_column_ocr(image, left, right, top, bottom, passes)
               for left, right, passes in zip(edges, edges[1:], scans)]
    positions = []
    tolerance = max(4, height)
    for column in (columns[3], columns[0], columns[1], columns[4]):
        for line in column:
            for y, _ in line:
                if all(abs(y - existing) > tolerance for existing in positions):
                    positions.append(y)

    rows = []
    for y in sorted(positions):
        names, amounts, units, starts, ends = [[text for lines in column for center, text in lines
                                               if abs(center - y) <= tolerance] for column in columns]
        key = _read_rate_name(names)
        start = next((day for text in starts if (day := _read_rate_date(text))), "")
        end = next((day for text in ends if (day := _read_rate_date(text))), "")
        indefinite = any(SequenceMatcher(None, _normalized_label(text), "bezterminowo").ratio() >= 0.87
                         for text in ends)
        detected_unit = next((match[1].casefold() for text in units if (match := UNIT_RE.match(text))), "")
        normalized_unit = {"zł": "zł", "zl": "zł", "pln": "zł", "%": "%", "godz": "godz.", "godz.": "godz."}
        unit = normalized_unit.get(detected_unit) or RATE_UNITS.get(key, "inne")
        value = _read_rate_amount(amounts, unit)
        if not key and not start and not end and not value:
            continue
        raw = " | ".join(candidates[0] if candidates else "" for candidates in (names, amounts, units, starts, ends))
        rows.append({"key": key, "value": value, "unit": unit, "valid_from": start, "valid_to": end,
                     "indefinite": indefinite, "raw": raw,
                     "requires_review": not (key and value and start and (end or indefinite))
                     or unit != RATE_UNITS.get(key) or bool(end and end < start)})
    return rows


def parse_rate_clipboard(text="", html=""):
    """Przetwarza ogólny tekst/HTML tabelaryczny bez zakładania układu strony źródłowej."""
    rows = []
    if html:
        parser = _TableText(); parser.feed(html); rows = parser.rows
    if not rows and text:
        rows = [re.split(r"\t|\s{2,}|\s*\|\s*", line.strip()) for line in text.splitlines() if line.strip()]
    return [row for cells in rows if (row := _parse_rate_row(" | ".join(cells))) is not None]


def _item(text, editable=False):
    item = QTableWidgetItem(text)
    if not editable: item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return item


def display_rate_value(key, value):
    number = Decimal(str(value))
    if RATE_UNITS.get(key) == "zł":
        return f"{number / 100:,.2f}".replace(",", " ").replace(".", ",")
    text = format(number, "f")
    if "." in text: text = text.rstrip("0").rstrip(".")
    return text.replace(".", ",")


def default_rate_name(key):
    return re.sub(r"\s*\([^)]*\)\s*$", "", RATE_LABELS.get(key, key))


def unit_free_rate_name(key, value):
    value = str(value or default_rate_name(key)).strip()
    value = re.sub(r"\s*\((?:zł|pln|%|godz\.?|%\s*zasiłku)\)\s*$", "", value, flags=re.I)
    return re.sub(r"\s+(?:zł|pln|%|godz\.?)\s*$", "", value, flags=re.I).strip()


def stored_rate_value(key, value):
    number = Decimal(str(value).replace("zł", "").replace("%", "").replace(",", ".").replace(" ", "").strip())
    return str(int((number * 100).to_integral_value())) if RATE_UNITS.get(key) == "zł" else str(number)


def display_rate_date(value):
    try: return date.fromisoformat(value).strftime("%d.%m.%Y") if value else ""
    except ValueError: return value


def display_timestamp(value):
    try: return date.fromisoformat(value[:10]).strftime("%d.%m.%Y") + (", " + value[11:16] if len(value) >= 16 else "")
    except (ValueError, TypeError): return value or ""


def parse_iso_date(value):
    value = value.strip()
    if not value: return ""
    if re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{4}", value):
        day, month, year = map(int, value.split("."))
        return date(year, month, day).isoformat()
    return date.fromisoformat(value).isoformat()


class RateEntryDialog(QDialog):
    def __init__(self, parent, *, key=None, value="", valid_from=None, valid_to="", source="Wprowadzono ręcznie",
                 legal_basis="", display_name=""):
        super().__init__(parent)
        self.setWindowTitle("Dodaj stawkę / wskaźnik")
        self.setMinimumWidth(520)
        form = QFormLayout(self)
        self.key = QComboBox()
        for item_key, label in RATE_LABELS.items(): self.key.addItem(label, item_key)
        if key:
            index = self.key.findData(key)
            if index >= 0: self.key.setCurrentIndex(index)
        if key and RATE_UNITS.get(key) == "zł" and value:
            try: value = str(Decimal(value) / 100).replace(".", ",")
            except Exception: pass
        self.name = QLineEdit(display_name or default_rate_name(key or self.key.currentData()))
        self.name.setPlaceholderText("Nazwa wskaźnika")
        self.value = QLineEdit(value); self.value.setPlaceholderText("Wartość liczbowa")
        self.start = QDateEdit(QDate.fromString(valid_from, "yyyy-MM-dd") if valid_from else QDate.currentDate())
        self.start.setDateRange(QDate(1900, 1, 1), QDate(2099, 12, 31))
        self.start.setCalendarPopup(True); self.start.setDisplayFormat("dd.MM.yyyy")
        self.no_end = QCheckBox("Bezterminowo"); self.no_end.setChecked(not valid_to)
        end_date = QDate.fromString(valid_to, "yyyy-MM-dd") if valid_to else self.start.date()
        self.end = QDateEdit(end_date)
        self.end.setDateRange(self.start.date(), QDate(2099, 12, 31))
        self.end.setCalendarPopup(True); self.end.setDisplayFormat("dd.MM.yyyy"); self.end.setEnabled(bool(valid_to))
        self.start.dateChanged.connect(self._start_changed)
        end_row = QWidget(); end_layout = QHBoxLayout(end_row); end_layout.setContentsMargins(0,0,0,0)
        end_layout.addWidget(self.end, 1); end_layout.addWidget(self.no_end)
        self.unit = QComboBox(); self.unit.addItems(("zł", "%", "godz.", "inne"))
        if key and key in RATE_UNITS: self.unit.setCurrentText(RATE_UNITS[key])
        self.key.currentIndexChanged.connect(lambda: self.unit.setCurrentText(RATE_UNITS.get(self.key.currentData(), self.unit.currentText())))
        self.key.currentIndexChanged.connect(lambda: self.name.setText(default_rate_name(self.key.currentData())) if not self.name.text().strip() else None)
        self.no_end.toggled.connect(lambda checked: self.end.setEnabled(not checked))
        self.source = QLineEdit(source)
        self.basis = QLineEdit(legal_basis); self.basis.setPlaceholderText("Opcjonalna podstawa / opis źródła")
        for label, widget in (("Rodzaj wskaźnika", self.key), ("Nazwa wskaźnika", self.name),
                              ("Wartość", self.value), ("Jednostka", self.unit),
                              ("Obowiązuje od", self.start), ("Obowiązuje do", end_row),
                              ("Źródło danych", self.source), ("Podstawa / notatka", self.basis)):
            form.addRow(label, widget)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("Zapisz")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        buttons.accepted.connect(self.validate_and_accept); buttons.rejected.connect(self.reject); form.addRow(buttons)

    def validate_and_accept(self):
        if not self.name.text().strip() or not self.value.text().strip() or not self.source.text().strip():
            QMessageBox.warning(self, "Niepełne dane", "Uzupełnij nazwę, wartość i źródło danych.")
            return
        if not self.no_end.isChecked() and self.end.date() < self.start.date():
            QMessageBox.warning(self, "Nieprawidłowy okres", "Data końcowa nie może poprzedzać daty początkowej.")
            return
        self.accept()

    def _start_changed(self, value):
        self.end.setMinimumDate(value)
        if self.end.date() < value:
            self.end.setDate(value)

    def values(self):
        return (self.key.currentData(), self.value.text(), self.start.date().toString("yyyy-MM-dd"),
                "" if self.no_end.isChecked() else self.end.date().toString("yyyy-MM-dd"),
                self.basis.text(), self.source.text(), self.unit.currentText(), unit_free_rate_name(self.key.currentData(), self.name.text()))


class RateImportDialog(QDialog):
    """Podgląd i ręczne zatwierdzenie importu schowka; niczego nie zapisuje sam."""
    def __init__(self, parent, store, *, preview="", rows=(), preview_image=None):
        super().__init__(parent)
        self.store = store
        self.worker = None
        self.existing = store.rates()
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.setWindowTitle("Wklej dane – stawki i wskaźniki")
        available = self.screen().availableGeometry()
        self.resize(min(1660, available.width() - 40), min(720, available.height() - 70))
        root = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.add_image = QPushButton("Dodaj zrzut ze schowka")
        self.add_image.clicked.connect(self.read_clipboard)
        controls.addWidget(self.add_image)
        controls.addStretch()
        add = QPushButton("Dodaj wiersz")
        add.clicked.connect(lambda: self.append_rows([{}]))
        controls.addWidget(add)
        root.addLayout(controls)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.previews = QStackedWidget()
        self.preview = ScreenshotPreview()
        self.text_preview = QTextEdit()
        self.text_preview.setReadOnly(True)
        self.text_preview.setPlainText(preview)
        self.previews.addWidget(self.text_preview)
        self.previews.addWidget(self.preview)
        split.addWidget(self.previews)
        self.table = QTableWidget(0, 9); self.table.setHorizontalHeaderLabels(
            ("", "Wykryte dane OCR", "Nazwa wskaźnika", "Dotychczasowa wartość", "Nowa wartość",
             "Jednostka", "Obowiązuje od", "Obowiązuje do", "Sprawdzenie"))
        self.selection_header = SelectionHeader(self.table)
        self.table.setHorizontalHeader(self.selection_header)
        self.selection_header.setMinimumSectionSize(65)
        self.selection_header.select_all_changed.connect(self.select_all)
        self.table.verticalHeader().hide(); self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        for column, width in enumerate((105, 240, 260, 145, 105, 78, 105, 105, 150)):
            self.table.setColumnWidth(column, width)
        self.table.itemChanged.connect(self.item_changed)
        self.table.cellClicked.connect(self.select_source)
        split.addWidget(self.table)
        split.setSizes([320, 960])
        root.addWidget(split, 1)
        self.message = QLabel()
        self.message.setWordWrap(True)
        root.addWidget(self.message)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Anuluj")
        self.save = buttons.addButton("Zapisz zaznaczone", QDialogButtonBox.ButtonRole.AcceptRole)
        self.save.clicked.connect(self.commit); buttons.rejected.connect(self.reject); root.addWidget(buttons)
        self.accepted_rows = []
        self.append_rows(rows)
        if preview_image is not None:
            self.start_ocr(preview_image)
        else:
            self.notify("Popraw dane i zaznacz wiersze do zapisania." if rows else "Nie znaleziono wierszy w schowku.")

    def notify(self, message):
        self.message.setText(message)

    def read_clipboard(self):
        image = QApplication.clipboard().image()
        if image.isNull():
            self.notify("Schowek nie zawiera obrazu. Skopiuj zrzut ekranu i spróbuj ponownie.")
            return
        self.start_ocr(image)

    def start_ocr(self, image):
        if self.worker is not None:
            return
        self.active_image = self.preview.add_image(image)
        self.previews.setCurrentWidget(self.preview)
        self.add_image.setEnabled(False)
        self.save.setEnabled(False)
        self.notify("Trwa lokalne rozpoznawanie tekstu…")
        self.worker = OcrWorker(image, read_image=recognize_rate_screenshot)
        self.worker.signals.done.connect(self.recognition_finished, Qt.ConnectionType.QueuedConnection)
        QThreadPool.globalInstance().start(self.worker)

    @Slot(object, str)
    def recognition_finished(self, rows, message):
        self.worker = None
        self.add_image.setEnabled(True)
        self.append_rows(rows or [], self.active_image)
        self.notify(message or (f"Odczytane wiersze: {len(rows)}. Sprawdź przypisane dane przed zapisaniem." if rows else
                                "Nie znaleziono wierszy. Dodaj wyraźniejszy zrzut lub wpisz dane ręcznie."))

    def select_source(self, row, _column):
        image_number = self.table.item(row, 1).data(Qt.ItemDataRole.UserRole)
        if image_number:
            self.previews.setCurrentWidget(self.preview)
            self.preview.show_image(image_number)
        elif self.text_preview.toPlainText():
            self.previews.setCurrentWidget(self.text_preview)

    def select_all(self, checked):
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        with QSignalBlocker(self.table):
            for row in range(self.table.rowCount()):
                self.table.item(row, 0).setCheckState(state)
        self.update_selection()

    def update_selection(self):
        count = self.table.rowCount()
        selected = sum(self.table.item(row, 0).checkState() == Qt.CheckState.Checked for row in range(count))
        self.selection_header.update_state(count, selected)
        self.save.setEnabled(self.worker is None and selected > 0)

    def item_changed(self, item):
        if item.column() == 0:
            self.update_selection()
        elif item.column() in (4, 6, 7):
            self.update_result(item.row())

    def append_rows(self, rows, image_number=0):
        with QSignalBlocker(self.table):
            for row in rows:
                self.add_row(row, image_number)
        self.update_selection()

    def add_row(self, row, image_number):
        idx = self.table.rowCount(); self.table.insertRow(idx)
        check = QTableWidgetItem(); check.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
        check.setCheckState(Qt.CheckState.Unchecked); self.table.setItem(idx, 0, check)
        source = _item(row.get("raw", ""))
        source.setToolTip(source.text())
        source.setData(Qt.ItemDataRole.UserRole, image_number)
        source.setData(Qt.ItemDataRole.UserRole + 1, bool(row.get("requires_review")))
        self.table.setItem(idx, 1, source)
        key = QComboBox()
        key.addItem("— wybierz —", None)
        for item_key, label in RATE_LABELS.items(): key.addItem(label, item_key)
        selected = key.findData(row.get("key")); key.setCurrentIndex(max(0, selected)); self.table.setCellWidget(idx, 2, key)
        self.table.setItem(idx, 4, _item(row.get("value", ""), True))
        unit = QComboBox(); unit.addItems(("zł", "%", "godz.", "inne")); unit.setCurrentText(row.get("unit") or RATE_UNITS.get(row.get("key"), "inne")); self.table.setCellWidget(idx, 5, unit)
        self.table.setItem(idx, 6, _item(display_rate_date(row.get("valid_from", "")), True))
        until = display_rate_date(row.get("valid_to", "")) or ("Bezterminowo" if row.get("indefinite") else "")
        self.table.setItem(idx, 7, _item(until, True))
        key.currentIndexChanged.connect(lambda: self.update_result(idx))
        unit.currentIndexChanged.connect(lambda: self.update_result(idx))
        self.update_result(idx)
        if image_number and self.table.item(idx, 8).text() in ("Nowy wskaźnik", "Zmieniona", "Zgodna"):
            check.setCheckState(Qt.CheckState.Checked)

    def values_at(self, row):
        key = self.table.cellWidget(row, 2).currentData()
        value = "".join(self.table.item(row, 4).text().split()).replace(",", ".")
        unit = self.table.cellWidget(row, 5).currentText()
        start = parse_iso_date(self.table.item(row, 6).text())
        end_text = self.table.item(row, 7).text().strip()
        end = "" if end_text.casefold() == "bezterminowo" else parse_iso_date(end_text)
        if not key or not value or not start:
            raise ValueError("uzupełnij nazwę, wartość i datę rozpoczęcia")
        if not re.fullmatch(r"\d+(?:\.\d+)?", value):
            raise ValueError("popraw format wartości liczbowej")
        number = Decimal(value)
        if not number.is_finite() or number < 0:
            raise ValueError("wpisz nieujemną wartość liczbową")
        if end and end < start:
            raise ValueError("data końcowa nie może być wcześniejsza od początkowej")
        return key, value, unit, start, end

    def same_entry(self, key, value, unit, start, end):
        stored = Decimal(stored_rate_value(key, value))
        return any(entry["key"] == key and entry.get("unit") == unit and entry["valid_from"] == start
                   and (entry.get("valid_to") or "") == end and Decimal(entry["value"]) == stored
                   and entry.get("status") != "Archiwalna" for entry in self.existing)

    def update_result(self, row):
        key = self.table.cellWidget(row, 2).currentData()
        start = self.table.item(row, 6).text()
        try:
            day = parse_iso_date(start) or date.today().isoformat()
        except ValueError:
            day = date.today().isoformat()
        old = self.store.rates_for(day).get(key)
        result = "Wymaga weryfikacji"
        try:
            key, value, unit, start, end = self.values_at(row)
            if self.same_entry(key, value, unit, start, end):
                result = "Duplikat"
            elif unit == RATE_UNITS.get(key) and not self.table.item(row, 1).data(Qt.ItemDataRole.UserRole + 1):
                result = ("Nowy wskaźnik" if not old else "Zgodna" if
                          Decimal(old["value"]) == Decimal(stored_rate_value(key, value)) else "Zmieniona")
        except (ValueError, InvalidOperation):
            pass
        status = _item(result)
        colors = {"Zgodna": ("#203e36", "#caecdb"), "Zmieniona": ("#55432a", "#ffe4a8"),
                  "Nowy wskaźnik": ("#233c51", "#d9ecfb"), "Wymaga weryfikacji": ("#4d3441", "#ffe0e8"),
                  "Duplikat": ("#55432a", "#ffe4a8")}
        bg, fg = colors[result]; status.setBackground(QBrush(QColor(bg))); status.setForeground(QBrush(QColor(fg)))
        with QSignalBlocker(self.table):
            self.table.setItem(row, 3, _item(display_rate_value(key, old["value"]) if old else "—"))
            self.table.setItem(row, 8, status)

    def commit(self):
        selected = []
        for row in range(self.table.rowCount()):
            if self.table.item(row, 0).checkState() != Qt.CheckState.Checked: continue
            try:
                key, value, unit, start, end = self.values_at(row)
            except (ValueError, InvalidOperation) as error:
                reason = ("popraw format wartości liczbowej" if isinstance(error, InvalidOperation) else str(error))
                QMessageBox.warning(self, "Sprawdź dane", f"Wiersz {row + 1} – {reason}.")
                return
            if self.same_entry(key, value, unit, start, end):
                QMessageBox.warning(self, "Duplikat", f"Wpis z wiersza {row + 1} jest już w bazie. Odznacz go lub popraw dane.")
                return
            mismatch = unit != RATE_UNITS.get(key, unit)
            needs_review = mismatch or bool(self.table.item(row, 8).text() == "Wymaga weryfikacji")
            image_number = self.table.item(row, 1).data(Qt.ItemDataRole.UserRole)
            source = "Schowek (lokalny OCR)" if image_number else "Schowek (wklejone dane)"
            selected.append((key, value, start, end, "", source, "W edycji", unit, needs_review))
        if not selected:
            QMessageBox.information(self, "Brak zaznaczonych danych", "Zaznacz co najmniej jeden wiersz."); return
        if QMessageBox.question(self, "Zapisz wersje robocze", f"Zapisujesz {len(selected)} wpisów w statusie „W edycji”. Kalkulatory nadal będą używać poprzednich zatwierdzonych wartości. Kontynuować?") != QMessageBox.StandardButton.Yes: return
        try:
            self.store.add_rates(selected)
        except (ValueError, InvalidOperation, OSError, sqlite3.Error) as error:
            QMessageBox.warning(self, "Nie zapisano importu", str(error)); return
        self.accepted_rows = selected; self.accept()


class StipendRatesPage(QWidget):
    def __init__(self, parent=None, *, back=None, store_path=None):
        super().__init__(parent); self.back = back; self.store = StipendStore(store_path)
        self.setObjectName("stipendRatesPage")
        root = QVBoxLayout(self); root.setContentsMargins(0, 0, 0, 0); root.setSpacing(12)
        bar = QHBoxLayout(); self.back_tile = OfficeTile("Powrót", "back", self.go_back); bar.addWidget(self.back_tile)
        title_box = QVBoxLayout(); title = QLabel("Stawki i wskaźniki"); title.setObjectName("pageTitle"); title_box.addWidget(title)
        self.updated_label = QLabel(); self.updated_label.setObjectName("mutedText"); title_box.addWidget(self.updated_label); bar.addLayout(title_box, 1)
        self.paste_tile = OfficeTile("Wklej dane", "paste", self.paste)
        bar.addWidget(self.paste_tile)
        for label, icon, callback in (("Dodaj stawkę", "add", self.add_rate),
                                      ("Historia", "history", self.history), ("Źródło danych", "source", self.source_info)):
            bar.addWidget(OfficeTile(label, icon, callback))
        root.addLayout(bar)
        self.filters = []
        self.table = QTableWidget(1, 9); self.table.setHorizontalHeaderLabels(
            ("Lp.", "Nazwa wskaźnika", "Wartość", "Jednostka", "Obowiązuje od", "Obowiązuje do", "Data aktualizacji", "Status", "Wymaga weryfikacji"))
        self.table.setAlternatingRowColors(True); self.table.verticalHeader().hide(); self.table.setSortingEnabled(False)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter)
        self.table.horizontalHeader().setFixedHeight(42)
        widths=(45,390,110,85,130,145,150,145,140)
        for i,width in enumerate(widths): self.table.setColumnWidth(i,width)
        for i in range(9):
            editor = QLineEdit(); editor.setPlaceholderText("Filtruj"); editor.textChanged.connect(self.refresh)
            if i == 0:
                editor.setPlaceholderText(""); editor.setEnabled(False)
            self.filters.append(editor); self.table.setCellWidget(0, i, editor)
        self.table.setRowHeight(0, 40)
        clear = QPushButton("Wyczyść filtry"); clear.clicked.connect(self.clear_filters)
        tools = QHBoxLayout(); tools.addWidget(clear); tools.addStretch()
        tools.addWidget(QLabel("Ostrzegaj przed końcem stawki:"))
        self.expiry_days=QSpinBox(); self.expiry_days.setRange(0,365); self.expiry_days.setSuffix(" dni")
        settings=profile_settings(); self.expiry_days.setValue(int(settings.value("stipend_rate_expiry_days",30)))
        self.expiry_days.valueChanged.connect(lambda value:(settings.setValue("stipend_rate_expiry_days",value),self.refresh()))
        tools.addWidget(self.expiry_days); root.addLayout(tools)
        root.addWidget(self.table, 1)
        self.visible_rates = []
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.rate_context_menu)
        self.table.cellDoubleClicked.connect(self.edit_rate_row)
        self.status = QLabel("Wskaźniki: wygasające, brakujące i przyszłe zatwierdzone stawki.")
        self.status.setObjectName("mutedText"); self.status.setWordWrap(True); root.addWidget(self.status)
        self.refresh()

    def go_back(self):
        if self.back: self.back()
    def clear_filters(self):
        for editor in self.filters: editor.clear()
    def refresh(self, *_):
        rows = self.store.rates(); needle = [x.text().casefold() for x in self.filters]
        rows = [row for row in rows if all(not term or term in str(value).casefold() for term, value in zip(needle,
            ("", unit_free_rate_name(row["key"], row.get("display_name")), row["value"], row.get("unit", RATE_UNITS.get(row["key"], "inne")), display_rate_date(row["valid_from"]), display_rate_date(row["valid_to"]) if row.get("valid_to") else "bezterminowo", display_timestamp(row.get("updated_at") or row["created_at"]), row.get("status", "Zatwierdzona"))))]
        self.table.blockSignals(True); self.table.setSortingEnabled(False); self.table.setRowCount(len(rows) + 1)
        self.visible_rates = rows
        for r, row in enumerate(rows):
            rr = r + 1
            values = (str(r + 1), unit_free_rate_name(row["key"], row.get("display_name")),
                      display_rate_value(row["key"], row["value"]), row.get("unit") or RATE_UNITS.get(row["key"], "inne"),
                      display_rate_date(row["valid_from"]),
                      display_rate_date(row["valid_to"]) if row.get("valid_to") else "Bezterminowo",
                      display_timestamp(row.get("updated_at") or row["created_at"]),
                      row.get("status", "Zatwierdzona"), "Tak" if row.get("requires_review") else "Nie")
            for col, value in enumerate(values):
                item = _item(str(value))
                if col == 0: item.setData(Qt.ItemDataRole.UserRole, row["id"])
                if col in (1, 2, 8):
                    item.setToolTip("\n".join(text for text in (row.get("source"), row.get("legal_basis")) if text))
                self.table.setItem(rr, col, item)
            status_item = self.table.item(rr, 7)
            status_colors = {"Zatwierdzona": ("#203e36", "#caecdb"), "W edycji": ("#55432a", "#ffe4a8"), "Archiwalna": ("#35404c", "#c1cbd5")}
            bg, fg = status_colors.get(status_item.text(), ("#203e36", "#caecdb"))
            status_item.setBackground(QBrush(QColor(bg))); status_item.setForeground(QBrush(QColor(fg)))
            status_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter)
            self.table.setRowHeight(rr, 36)
            if row.get("requires_review"):
                for col in range(9):
                    item = self.table.item(rr, col)
                    if item: item.setBackground(QBrush(QColor("#4d3441")))
            if row.get("status") == "Archiwalna":
                for col in range(9):
                    item = self.table.item(rr, col)
                    if item: item.setForeground(QBrush(QColor("#8d9aaa")))
        self.table.setRowHeight(0, 40)
        stamp = max((row.get("updated_at") or row["created_at"] for row in self.store.rates()), default="brak wpisów")
        self.updated_label.setText(f"Ostatnia aktualizacja bazy: {display_timestamp(stamp) if stamp != 'brak wpisów' else stamp}")
        today = date.today().isoformat(); warning_end = date.fromordinal(date.today().toordinal() + self.expiry_days.value()).isoformat()
        all_rates = self.store.rates()
        active = [r for r in all_rates if r.get("status") == "Zatwierdzona"]
        known = {r["key"] for r in active if not r.get("requires_review") and r.get("valid_from", "") <= today and (not r.get("valid_to") or r["valid_to"] >= today)}
        required = ("benefit_grosze", "benefit_after_90_grosze", "training_percent", "training_min_percent", "training_min_hours", "pension_percent", "disability_percent", "accident_percent")
        missing = [RATE_LABELS[k] for k in required if k not in known]
        expiring = [f"{unit_free_rate_name(r['key'],r.get('display_name'))} — {display_rate_date(r['valid_to'])}" for r in active if r.get("valid_to") and today <= r["valid_to"] <= warning_end]
        future = [f"{unit_free_rate_name(r['key'],r.get('display_name'))} — od {display_rate_date(r['valid_from'])}" for r in active if r.get("valid_from", "") > today]
        parts = []
        if missing: parts.append("Brak zatwierdzonych wskaźników: " + ", ".join(missing) + ".")
        if expiring: parts.append("Wygasające w ustawionym okresie: " + "; ".join(expiring) + ".")
        if future: parts.append("Zatwierdzone przyszłe stawki: " + "; ".join(future) + ".")
        if not parts: parts.append("Wskaźniki: brak braków i stawek wygasających w ustawionym okresie.")
        self.status.setText(" ".join(parts))
        self.table.blockSignals(False)

    def edit_rate_row(self, row_number, _column=0):
        if row_number < 1 or row_number > len(self.visible_rates): return
        row = self.visible_rates[row_number - 1]
        if row.get("status") != "W edycji": return
        dialog = RateEntryDialog(self, key=row["key"], value=row["value"], valid_from=row["valid_from"],
            valid_to=row.get("valid_to") or "", source=row.get("source") or "Wprowadzono ręcznie",
            legal_basis=row.get("legal_basis") or "", display_name=row.get("display_name") or default_rate_name(row["key"]))
        if dialog.exec() != QDialog.DialogCode.Accepted: return
        key, value, start, end, basis, source, unit, name = dialog.values()
        try:
            self.store.update_draft(row["id"], key=key, value=value, unit=unit, valid_from=start, valid_to=end,
                requires_review=unit != RATE_UNITS.get(key, unit), display_name=name, legal_basis=basis, source=source)
        except (ValueError, ArithmeticError, sqlite3.Error) as error:
            QMessageBox.warning(self, "Nie zapisano zmian", str(error)); return
        self.status.setText("Zapisano zmiany robocze. Kalkulatory używają ostatniej zatwierdzonej wersji.")
        self.refresh()

    def rate_context_menu(self, position):
        from PySide6.QtWidgets import QMenu
        row_number = self.table.rowAt(position.y())
        if row_number < 1 or row_number > len(self.visible_rates): return
        row = self.visible_rates[row_number - 1]
        menu = QMenu(self)
        edit_action = menu.addAction("Edytuj wskaźnik") if row.get("status") == "W edycji" else None
        new_version_action = menu.addAction("Dodaj nową wersję") if row.get("status") == "Zatwierdzona" else None
        menu.addSeparator(); status_menu = menu.addMenu("Zmień status")
        status_actions = {status: status_menu.addAction(status) for status in RATE_STATUSES if status != row.get("status")}
        cancel_action = menu.addAction("Anuluj zmiany robocze") if row.get("status") == "W edycji" else None
        selected = menu.exec(self.table.viewport().mapToGlobal(position))
        if selected == edit_action:
            self.edit_rate_row(row_number); return
        if selected == new_version_action:
            self.new_version(row_number, 0); return
        if selected == cancel_action:
            try: self.store.cancel_rate_edit(row["id"])
            except ValueError as error: QMessageBox.warning(self, "Nie anulowano zmian", str(error))
            self.refresh(); return
        new_status = next((status for status, action in status_actions.items() if selected == action), None)
        if new_status:
            self.change_status(row_number, new_status)

    def change_status(self, row_number, status):
        if row_number < 1 or row_number > len(self.visible_rates): return
        row = self.visible_rates[row_number - 1]
        try:
            self.store.set_rate_status(row["id"], status)
            if status == "Zatwierdzona":
                QMessageBox.information(self, "Stawka zatwierdzona", "Nowa wersja została zapisana i jest dostępna dla kalkulatorów.")
        except (ValueError, OSError, sqlite3.Error) as error:
            QMessageBox.warning(self, "Nie zmieniono statusu", str(error))
        self.refresh()

    def new_version(self, table_row, _column):
        if table_row < 1 or table_row - 1 >= len(self.visible_rates): return
        old = self.visible_rates[table_row - 1]
        dialog = RateEntryDialog(self, key=old["key"], value=old["value"],
                                 valid_from=date.today().isoformat(), source="Korekta ręczna",
                                 legal_basis=old.get("legal_basis") or "",
                                 display_name=old.get("display_name") or default_rate_name(old["key"]))
        if dialog.exec() != QDialog.DialogCode.Accepted: return
        key, value, start, end, basis, source, unit, name = dialog.values()
        if QMessageBox.question(self, "Potwierdź nową wersję", "Dotychczasowy wpis pozostanie w historii. Zapisać nowy okres obowiązywania?") != QMessageBox.StandardButton.Yes: return
        try: self.store.add_rate(key, value, start, end, basis, source=source, status="W edycji", unit=unit, display_name=name)
        except Exception as error: QMessageBox.warning(self, "Nie zapisano stawki", str(error)); return
        self.refresh()

    def add_rate(self):
        dialog=RateEntryDialog(self)
        if dialog.exec()!=QDialog.DialogCode.Accepted:return
        key,value,start,end,basis,source,unit,name=dialog.values()
        if QMessageBox.question(self,"Dodaj wersję roboczą","Nowy wskaźnik otrzyma status „W edycji” i nie będzie używany w kalkulatorach do czasu zatwierdzenia. Kontynuować?")!=QMessageBox.StandardButton.Yes:return
        try:self.store.add_rate(key,value,start,end,basis,source=source,status="W edycji",unit=unit,display_name=name)
        except Exception as error:QMessageBox.warning(self,"Nie zapisano stawki",str(error));return
        self.refresh()

    def history(self):
        dialog=QDialog(self);dialog.setWindowTitle("Historia stawek i wskaźników");dialog.resize(920,520)
        layout=QVBoxLayout(dialog);table=QTableWidget(0,8);table.setHorizontalHeaderLabels(("Wskaźnik","Wartość","Jednostka","Od","Do","Aktualizacja","Źródło","Status"));table.horizontalHeader().setStretchLastSection(True);table.setAlternatingRowColors(True);table.verticalHeader().hide()
        rows=self.store.rate_history();table.setRowCount(len(rows))
        for r,row in enumerate(rows):
            vals=(unit_free_rate_name(row["key"],row.get("display_name")),display_rate_value(row["key"],row["value"]),row.get("unit") or RATE_UNITS.get(row["key"],"inne"),display_rate_date(row["valid_from"]),display_rate_date(row["valid_to"]) if row.get("valid_to") else "Bezterminowo",display_timestamp(row.get("updated_at") or row["created_at"]),row.get("source",""),row.get("status","Zatwierdzona"))
            for c,val in enumerate(vals):
                cell=_item(str(val));table.setItem(r,c,cell)
                if row.get("status")=="Archiwalna":cell.setForeground(QBrush(QColor("#8d9aaa")))
        layout.addWidget(table);button=QPushButton("Zamknij");button.clicked.connect(dialog.accept);layout.addWidget(button);dialog.exec()

    def source_info(self):
        answer = QMessageBox(self)
        answer.setWindowTitle("Oficjalne źródło danych")
        answer.setText(f"Stawki dołączone do paczki sprawdzono {display_rate_date(VERIFIED_ON)}. "
                       "Najedź na nazwę wskaźnika, aby zobaczyć jego źródło i podstawę.\n\n"
                       f"Zestawienie Ministerstwa\n{MINISTRY_RATES_URL}")
        copy=answer.addButton("Kopiuj adres",QMessageBox.ButtonRole.ActionRole);answer.addButton("Zamknij",QMessageBox.ButtonRole.RejectRole);answer.exec()
        if answer.clickedButton() is copy: QApplication.clipboard().setText(MINISTRY_RATES_URL)

    def paste(self):
        clipboard = QApplication.clipboard()
        image = clipboard.image()
        if not image.isNull():
            dialog = RateImportDialog(self, self.store, preview_image=image)
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.refresh()
            return
        mime = clipboard.mimeData()
        text = mime.text() if mime and mime.hasText() else ""
        html = mime.html() if mime and mime.hasHtml() else ""
        if text or html:
            dialog = RateImportDialog(self, self.store, rows=parse_rate_clipboard(text, html),
                                      preview=text or "Dane tabelaryczne HTML ze schowka.")
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self.refresh()
        else:
            QMessageBox.information(self, "Brak danych", "Skopiuj tekst, tabelę HTML lub obraz tabeli wskaźników do schowka.")
