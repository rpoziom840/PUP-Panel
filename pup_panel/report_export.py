"""Eksport tabel do edytowalnego arkusza i do wydruku."""

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile
import re
import shutil
from zipfile import ZipFile, BadZipFile

from PySide6.QtCore import QMarginsF, QStandardPaths, QUrl
from PySide6.QtGui import QFont, QPageLayout, QPageSize, QTextDocument
from PySide6.QtPrintSupport import QPrinter
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QFileDialog, QMessageBox

from .app_profile import settings as profile_settings

OFFICE = "Powiatowy Urząd Pracy w Policach"
MONEY_FORMAT = "#,##0.00"


def format_amount(grosze):
    whole, fraction = divmod(abs(grosze), 100)
    grouped = f"{whole:,}".replace(",", "\u00a0")
    return f"{'-' if grosze < 0 else ''}{grouped},{fraction:02d}"


@dataclass(frozen=True)
class ReportColumn:
    title: str
    width: int
    money: bool = False
    difference: bool = False


@dataclass(frozen=True)
class TableReport:
    title: str
    metadata: tuple[tuple[str, str], ...]
    columns: tuple[ReportColumn, ...]
    rows: tuple[tuple, ...]
    total: tuple
    summary: tuple[tuple[str, int], ...] = ()
    row_colors: tuple[str, ...] = ()


def report_metadata(report):
    generated = datetime.now().astimezone()
    return (*report.metadata, ("Data wygenerowania raportu:",
                               generated.strftime("%d.%m.%Y r., godz. %H:%M:%S")))


def write_report(destination, report, format_name):
    """Wygeneruj raport w podanej ścieżce; wybór miejsca zapisu obsługuje eksporter."""
    destination = Path(destination)
    if format_name == "xlsx":
        from xlsxwriter.exceptions import XlsxWriterException

        try:
            write_xlsx(destination, report)
        except XlsxWriterException as error:
            raise OSError(str(error)) from error
    else:
        write_pdf(destination, report)


def safe_filename(value):
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", str(value)).strip(" .")
    value = re.sub(r"\s+", " ", value)
    if not value or value.upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
        value = f"raport-{value or 'PUP'}"
    return value[:160]


def verify_report(path, extension):
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        raise OSError("Plik nie istnieje albo jest pusty.")
    if extension == "xlsx":
        try:
            with ZipFile(path) as archive:
                if archive.testzip() is not None or "xl/workbook.xml" not in archive.namelist():
                    raise OSError("Wygenerowany plik XLSX jest niekompletny.")
        except BadZipFile as error:
            raise OSError("Wygenerowany plik nie jest poprawnym skoroszytem XLSX.") from error
    else:
        with path.open("rb") as stream:
            stream.seek(0)
            if not stream.read(5) == b"%PDF-":
                raise OSError("Wygenerowany plik nie ma poprawnego nagłówka PDF.")
            stream.seek(max(0, path.stat().st_size - 2048))
            if b"%%EOF" not in stream.read():
                raise OSError("Wygenerowany plik PDF nie został poprawnie zamknięty.")
        document = QPdfDocument(None)
        try:
            if document.load(str(path)) != QPdfDocument.Error.None_ or document.pageCount() < 1:
                raise OSError("Wygenerowany PDF nie może zostać otwarty jako dokument.")
        finally:
            document.close()


def _configure_report_dialog(dialog, initial_path, extension):
    """Ustaw Pulpit jako widoczny katalog oraz skrót w panelu bocznym."""
    desktop = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)
    shortcuts = [QUrl.fromLocalFile(path) for path in (
        desktop,
        QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation),
        QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation),
    ) if path and Path(path).is_dir()]
    if shortcuts:
        dialog.setSidebarUrls(shortcuts)
    initial = Path(initial_path).expanduser()
    if initial.parent.is_dir():
        dialog.setDirectory(str(initial.parent))
    dialog.selectFile(initial.name)
    dialog.setDefaultSuffix(extension)
    dialog.setNameFilter(f"{extension.upper()} (*.{extension})")


def _choose_report_path(parent, initial_path, extension):
    """Wybieraj przez Qt, aby ścieżka pochodziła z tego samego procesu aplikacji."""
    dialog = QFileDialog(parent, "Zapisz raport")
    dialog.setOption(QFileDialog.Option.DontUseNativeDialog, True)
    dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
    dialog.setFileMode(QFileDialog.FileMode.AnyFile)
    _configure_report_dialog(dialog, initial_path, extension)
    if dialog.exec() != QFileDialog.DialogCode.Accepted:
        return None
    files = dialog.selectedFiles()
    return files[0] if files else None


def _save_staged_file(staged, destination, extension):
    """Zapisz zweryfikowany raport i odtwórz poprzedni plik po błędzie zapisu."""
    staged, destination = Path(staged), Path(destination)
    backup = None
    if destination.exists():
        if not destination.is_file():
            raise IsADirectoryError(f"Ścieżka docelowa nie jest plikiem: {destination}")
        with NamedTemporaryFile(prefix="pup-panel-backup-", suffix=destination.suffix,
                                delete=False) as temporary_file:
            backup = Path(temporary_file.name)
        shutil.copyfile(destination, backup)
    try:
        # Zapis bezpośrednio do wybranej ścieżki jest potrzebny w katalogach
        # przekierowanych przez Windows/AppContainer, gdzie rename/QSaveFile
        # bywa blokowany mimo prawa do utworzenia pliku.
        shutil.copyfile(staged, destination)
        verify_report(destination, extension)
    except Exception:
        try:
            if backup is not None:
                shutil.copyfile(backup, destination)
            else:
                destination.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    finally:
        if backup is not None:
            backup.unlink(missing_ok=True)
def export_report_file(parent, report, extension, suggested_name):
    """Wspólny lokalny wybór lokalizacji, staging, weryfikacja pliku i retry."""
    extension = extension.lower().lstrip(".")
    if extension not in ("xlsx", "pdf"):
        raise ValueError(f"Nieobsługiwany format raportu: {extension}")
    settings = profile_settings(ini=True)
    desktop_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DesktopLocation)
    candidates = (
        desktop_dir,
        settings.value("reports/last_successful_directory", "", type=str),
        QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation),
        QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation),
        QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation),
    )
    default_dir = next((path for path in candidates if path and Path(path).is_dir()), "")
    if not default_dir:
        default_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.TempLocation)
    name = safe_filename(Path(str(suggested_name)).stem)
    default_path = str(Path(default_dir) / f"{name}.{extension}")
    while True:
        selected = _choose_report_path(parent, default_path, extension)
        if not selected:
            return None
        destination = Path(selected).expanduser()
        while destination.suffix.lower() == f".{extension}" and Path(destination.stem).suffix.lower() == f".{extension}":
            destination = destination.with_name(destination.stem)
        if destination.suffix.lower() != f".{extension}":
            destination = destination.with_suffix(f".{extension}")
        try:
            destination = destination.resolve(strict=False)
            if not destination.parent.is_dir():
                raise NotADirectoryError(f"Folder nie istnieje: {destination.parent}")
            # Raport twórz i waliduj w Temp. Do wybranego folderu zapisuj dopiero
            # kompletny plik, zachowując poprzednią zawartość przy błędzie.
            with NamedTemporaryFile(prefix="pup-panel-report-", suffix=f".{extension}",
                                    delete=False) as temporary_file:
                staged = Path(temporary_file.name)
            try:
                write_report(staged, report, extension)
                verify_report(staged, extension)
                _save_staged_file(staged, destination, extension)
            finally:
                staged.unlink(missing_ok=True)
        except (OSError, ValueError, ImportError) as error:
            QMessageBox.warning(parent, "Nie udało się zapisać raportu",
                                f"Lokalizacja: {destination}\nPrzyczyna: {error}\n\nWybierz inną lokalizację.")
            default_path = str(destination.parent / destination.name)
            continue
        settings.setValue("reports/last_successful_directory", str(destination.parent))
        settings.sync()
        QMessageBox.information(parent, "Raport zapisany", f"Raport zapisano w pliku:\n{destination}")
        return destination


def write_xlsx(path, report):
    from xlsxwriter import Workbook
    from xlsxwriter.utility import xl_col_to_name

    with Workbook(path) as book:
        sheet = book.add_worksheet("Zestawienie")
        base = {"font_name": "Segoe UI", "font_size": 10, "valign": "vcenter"}
        office = book.add_format({**base, "bold": True, "font_color": "#34516B"})
        title = book.add_format({**base, "bold": True, "font_size": 16, "font_color": "#10263D"})
        meta = book.add_format({**base, "font_color": "#34516B", "text_wrap": True})
        header = book.add_format({**base, "bold": True, "font_color": "#FFFFFF",
                                  "bg_color": "#25445F", "text_wrap": True})
        gap_header = book.add_format({**base, "bold": True, "font_color": "#FFFFFF",
                                     "bg_color": "#345D68", "text_wrap": True})
        gap_style = book.add_format({**base, "bg_color": "#E2F0F1", "num_format": MONEY_FORMAT})
        gap_total = book.add_format({**base, "bg_color": "#CBDFE1", "num_format": MONEY_FORMAT,
                                     "bold": True})
        gap_colors = {op: book.add_format({"font_color": color})
                      for op, color in ((">", "#17623A"), ("<", "#9E2525"))}
        row_styles = {}
        alert_styles = {}
        for fill in ("#FFFFFF", "#EDF3F8", "#D5E4F0"):
            for kind, number_format in (("text", None), ("money", MONEY_FORMAT), ("date", "dd.mm.yyyy")):
                options = {**base, "bg_color": fill, "font_color": "#10263D",
                           "bold": fill == "#D5E4F0", "text_wrap": kind == "text"}
                if number_format:
                    options["num_format"] = number_format
                row_styles[fill, kind] = book.add_format(options)
        for state, fill in (("upcoming", "#59472D"), ("overdue", "#58383D")):
            for kind, number_format in (("text", None), ("money", MONEY_FORMAT), ("date", "dd.mm.yyyy")):
                options = {**base, "bg_color": fill, "font_color": "#FFF2E6", "text_wrap": kind == "text"}
                if number_format: options["num_format"] = number_format
                alert_styles[state, kind] = book.add_format(options)

        last_column = max(3, len(report.columns) - 1)
        sheet.hide_gridlines(2)
        sheet.merge_range(0, 0, 0, last_column, OFFICE, office)
        sheet.merge_range(1, 0, 1, last_column, report.title, title)
        sheet.set_row(1, 27)
        metadata = report_metadata(report)
        for row, (label, value) in enumerate(metadata, 2):
            sheet.merge_range(row, 0, row, last_column, "", meta)
            sheet.write_string(row, 0, f"{label}  {value}", meta)
        summary_row = 3 + len(metadata)
        integer_format = book.add_format({**base, "bg_color": "#D5E4F0",
                                          "bold": True, "num_format": "0"})
        summary_money_format = row_styles["#D5E4F0", "money"]
        for row, (label, amount) in enumerate(report.summary, summary_row):
            sheet.merge_range(row, 0, row, 1, "", meta)
            sheet.write_string(row, 0, label, office)
            count = label.startswith("Liczba") or label.startswith("Pozycje") or label.startswith("Wyłącznie")
            value = amount / 100 if count else Decimal(amount) / 100
            number_style = integer_format if count else summary_money_format
            sheet.write_number(row, 2, value, number_style)
        if not report.columns:
            return
        header_row = summary_row + len(report.summary) + bool(report.summary)
        first_row = header_row + 1
        sheet.set_row(header_row, 30)
        for index, column in enumerate(report.columns):
            sheet.set_column(index, index, column.width)
            sheet.write_string(header_row, index, column.title, gap_header if column.difference else header)
        sheet.freeze_panes(first_row, 0)
        sheet.set_landscape()
        sheet.fit_to_pages(1, 0)
        sheet.repeat_rows(header_row)

        for index, row in enumerate(report.rows):
            fill = "#FFFFFF" if index % 2 == 0 else "#EDF3F8"
            alert = report.row_colors[index] if index < len(report.row_colors) else None
            for col, value in enumerate(row):
                column = report.columns[col]
                if value is not None and column.money:
                    sheet.write_number(first_row + index, col, Decimal(value) / 100,
                                       gap_style if column.difference else alert_styles[alert, "money"] if alert else row_styles[fill, "money"])
                elif isinstance(value, date):
                    sheet.write_datetime(first_row + index, col, datetime.combine(value, time()),
                                         alert_styles[alert, "date"] if alert else row_styles[fill, "date"])
                elif isinstance(value, int):
                    sheet.write_number(first_row + index, col, value, row_styles[fill, "text"])
                elif value is not None:
                    text_style = alert_styles[alert, "text"] if alert else row_styles[fill, "text"]
                    if column.title.casefold() in ("wynik", "sprawdzenie"):
                        background, foreground = {
                            "Zgodna": ("#203e36", "#caecdb"),
                            "Różnica kwotowa": ("#55432a", "#ffe4a8"),
                            "Niedopasowana": ("#4d3441", "#ffe0e8"),
                            "Tylko w ewidencji": ("#4d3441", "#ffe0e8"),
                            "Potencjalny duplikat": ("#51422e", "#ffe4a8"),
                        }.get(str(value), (fill, "#10263D"))
                        text_style = book.add_format({**base, "bg_color": background,
                                                       "font_color": foreground, "bold": True})
                    sheet.write_string(first_row + index, col, str(value), text_style)
                else:
                    sheet.write_blank(first_row + index, col, None, row_styles[fill, "text"])

        total_row = first_row + len(report.rows)
        sheet.set_row(total_row, 22)
        for col, value in enumerate(report.total):
            column = report.columns[col]
            style = gap_total if column.difference else row_styles["#D5E4F0", "money"]
            if column.difference:
                for op, color in gap_colors.items():
                    sheet.conditional_format(first_row, col, total_row, col,
                                             {"type": "cell", "criteria": op, "value": 0, "format": color})
            if value is None:
                sheet.write_blank(total_row, col, None, style if column.money else row_styles["#D5E4F0", "text"])
            elif column.money and report.rows:
                letter = xl_col_to_name(col)
                sheet.write_formula(total_row, col, f"=SUM({letter}{first_row + 1}:{letter}{total_row})",
                                    style, Decimal(value) / 100)
            elif column.money:
                sheet.write_number(total_row, col, Decimal(value) / 100, style)
            else:
                sheet.write_string(total_row, col, str(value or ""), row_styles["#D5E4F0", "text"])


def write_pdf(path, report):
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    printer.setOutputFileName(str(path))
    printer.setPageLayout(QPageLayout(QPageSize(QPageSize.PageSizeId.A4),
                                      QPageLayout.Orientation.Landscape,
                                      QMarginsF(11, 10, 11, 10)))
    printer.setDocName(report.title)
    document = QTextDocument()
    document.setDefaultFont(QFont("Segoe UI", 9))
    widths = sum(column.width for column in report.columns)
    headers = "".join(
        f'<th width="{column.width / widths:.3%}" bgcolor="{'#C7DEE3' if column.difference else '#DBE6EF'}" style="font-size:8pt">'
        f'{escape(column.title)}</th>'
        for column in report.columns
    )
    body = []
    pdf_rows = (*report.rows, report.total) if report.total else report.rows
    for index, row in enumerate(pdf_rows):
        total = bool(report.total) and index == len(report.rows)
        fill = "#D5E4F0" if total else ("#FFFFFF" if index % 2 == 0 else "#F1F5F8")
        alert = report.row_colors[index] if not total and index < len(report.row_colors) else None
        if alert: fill = {"upcoming": "#59472D", "overdue": "#58383D"}.get(alert, fill)
        cells = []
        for column, value in zip(report.columns, row):
            if value is None:
                text = ""
            elif column.money:
                text = format_amount(value)
            elif isinstance(value, date):
                text = value.strftime("%d.%m.%Y")
            else:
                text = str(value)
            text = escape(text)
            if total:
                text = f"<b>{text}</b>"
            align = "right" if column.money else "left"
            background = ("#CBDFE1" if total else "#E2F0F1") if column.difference else fill
            color = "#FFF2E6" if alert else "#10263D"
            if not total and not column.money and column.title.casefold() in ("wynik", "sprawdzenie"):
                background, color = {
                    "Zgodna": ("#203e36", "#caecdb"),
                    "Różnica kwotowa": ("#55432a", "#ffe4a8"),
                    "Niedopasowana": ("#4d3441", "#ffe0e8"),
                    "Tylko w ewidencji": ("#4d3441", "#ffe0e8"),
                    "Potencjalny duplikat": ("#51422e", "#ffe4a8"),
                    "Nowa pozycja": ("#233c51", "#d9ecfb"),
                }.get(str(value), (fill, color))
            if column.difference and value is not None:
                color = "#17623A" if value > 0 else "#9E2525" if value < 0 else color
            cells.append(f'<td bgcolor="{background}" align="{align}" style="color:{color}">{text}</td>')
        body.append(f"<tr>{''.join(cells)}</tr>")

    metadata = "<br>".join(f"<b>{escape(label)}</b> &nbsp; {escape(value)}"
                           for label, value in report_metadata(report))
    summary = " &nbsp; | &nbsp; ".join(
        f"<b>{escape(label)}</b> &nbsp; {format_amount(amount)} zł"
        for label, amount in report.summary
    )
    table = (f'<table width="100%" border="0" cellspacing="1" cellpadding="5">'
             f'<thead><tr>{headers}</tr></thead><tbody>{"".join(body)}</tbody></table>'
             if report.columns else "")
    summary_rows = []
    for label, amount in report.summary:
        count = label.startswith("Liczba") or label.startswith("Pozycje") or label.startswith("Wyłącznie")
        rendered = str(amount // 100) if count else f"{format_amount(amount)} zł"
        summary_rows.append(f"<tr><td><b>{escape(label)}</b></td><td>{escape(rendered)}</td></tr>")
    summary_table = (f'<table width="62%" border="0" cellspacing="1" cellpadding="4">'
                     f'{"".join(summary_rows)}</table>' if summary_rows else "")
    document.setHtml(f"""
        <body style="color:#10263D">
        <p style="font-size:10pt; font-weight:bold; margin-bottom:3px">{OFFICE}</p>
        <h1 style="font-size:17pt; margin-top:0">{escape(report.title)}</h1>
        <p>{metadata}</p>{f"<p>{summary}</p>" if summary else ""}
        {table}<br>{summary_table}</body>
    """)
    document.print_(printer)
    if path.stat().st_size == 0:
        raise OSError("Nie udało się utworzyć dokumentu PDF.")
