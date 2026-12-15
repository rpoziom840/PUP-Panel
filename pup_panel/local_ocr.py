"""Lokalny OCR Windows i niezależne od dostawcy wydzielanie wierszy ze zrzutu."""

from dataclasses import dataclass
import re
from statistics import median
from time import monotonic, sleep

from PySide6.QtCore import QBuffer, QIODevice, QObject, QRunnable, Qt, Signal
from PySide6.QtGui import QImage


@dataclass(frozen=True)
class Word:
    text: str
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class RecognizedRow:
    text: str
    reference: str
    label: str
    amount: str
    extra: tuple = ()
    review: frozenset = frozenset()


MONEY = re.compile(r"(?<![\w/.,-])(?:[0-9]{1,3}(?:[ \u00a0\u202f][0-9]{3})+|[0-9]+)[,.]\s*[0-9]{2}(?![\w/.,])")
IDENTIFIER = re.compile(r"(?=.*[0-9])[\w./-]+", re.UNICODE)


def word_lines(words):
    """Łącz słowa na podobnej wysokości i oszacuj pola bez szablonu ekranu."""
    if not words:
        return [], 0
    height = median(word.height for word in words)
    lines = []
    line_top = None
    for word in sorted(words, key=lambda item: (item.y + item.height / 2, item.x)):
        middle = word.y + word.height / 2
        if line_top is None or middle - line_top > max(4, height * 0.72):
            lines.append([])
            line_top = middle
        lines[-1].append(word)
    return lines, height


def recognize_rows(words, guides=()):
    lines, height = word_lines(words)
    rows = []
    for line in lines:
        ordered = sorted(line, key=lambda item: item.x)
        cells = [[]]
        right = ordered[0].x
        for word in ordered:
            if word.x - right > max(12, height * 1.15):
                cells.append([])
            cells[-1].append(word.text)
            right = word.x + word.width
        cells = [" ".join(cell) for cell in cells]
        text = "  |  ".join(cells)
        amount = ""
        amount_cell = None
        for index in reversed(range(len(cells))):
            matches = list(MONEY.finditer(cells[index]))
            if matches:
                match = matches[-1]
                amount = re.sub(r"([,.])\s+", r"\1", match.group()).replace(".", ",")
                cells[index] = (cells[index][:match.start()] + cells[index][match.end():]).strip()
                cells[index] = re.sub(r"^(PLN|zł)$", "", cells[index], flags=re.IGNORECASE)
                amount_cell = index
                break
        reference = ""
        if cells and amount_cell != 0 and IDENTIFIER.fullmatch(cells[0]):
            reference = cells.pop(0)
        label = " ".join(cell for cell in cells if cell)
        if not reference and amount and IDENTIFIER.fullmatch(label):
            reference, label = label, ""
        rows.append(RecognizedRow(text, reference, label, amount))
    return rows


def winrt_result(operation):
    from winrt.windows.foundation import AsyncStatus

    deadline = monotonic() + 12
    while operation.status == AsyncStatus.STARTED:
        if monotonic() >= deadline:
            operation.cancel()
            raise RuntimeError("Lokalny OCR przekroczył czas oczekiwania.")
        sleep(0.02)
    return operation.get_results()


def windows_words(payload):
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    languages = list(OcrEngine.available_recognizer_languages)
    polish = next((language for language in languages if language.language_tag.split("-")[0] == "pl"), None)
    engine = OcrEngine.try_create_from_language(polish) if polish is not None else (
        OcrEngine.try_create_from_user_profile_languages()
    )
    if engine is None and languages:
        engine = OcrEngine.try_create_from_language(languages[0])
    if engine is None:
        raise RuntimeError("Brak lokalnego języka OCR. Zainstaluj w Windows składnik rozpoznawania tekstu.")
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    try:
        writer.write_bytes(payload)
        winrt_result(writer.store_async())
        writer.detach_stream()
        stream.seek(0)
        decoder = winrt_result(BitmapDecoder.create_async(stream))
        bitmap = winrt_result(decoder.get_software_bitmap_async())
        try:
            result = winrt_result(engine.recognize_async(bitmap))
            words = []
            for line in result.lines:
                for word in line.words:
                    rect = word.bounding_rect
                    words.append(Word(word.text, rect.x, rect.y, rect.width, rect.height))
            return words
        finally:
            bitmap.close()
    finally:
        writer.close()
        stream.close()


def grid_guides(image):
    """Wykryj długie pionowe linie oddzielające komórki."""
    gray = image.convertToFormat(QImage.Format.Format_Grayscale8)
    pixels = gray.constBits()
    stride = gray.bytesPerLine()
    scan_rows = range(2, gray.height() - 2, max(1, gray.height() // 80))
    if len(scan_rows) < 8:
        return ()
    threshold = len(scan_rows) * 0.53
    hits = []
    for x in range(3, gray.width() - 3):
        score = 0
        for y in scan_rows:
            i = y * stride + x
            center = pixels[i]
            left, right = pixels[i - 2], pixels[i + 2]
            score += (center + 16 < min(left, right) or center - 16 > max(left, right))
        if score >= threshold:
            if hits and x - hits[-1] <= 3:
                continue
            hits.append(x)
    return tuple(hits)


def image_words(image):
    try:
        from winrt.runtime import ApartmentType, init_apartment, uninit_apartment
        from winrt.windows.media.ocr import OcrEngine
    except ImportError as error:
        raise RuntimeError("Lokalny OCR Windows wymaga bibliotek z requirements.txt.") from error
    init_apartment(ApartmentType.MULTI_THREADED)
    try:
        bound = OcrEngine.max_image_dimension
        if max(image.width(), image.height()) > bound:
            image = image.scaled(bound, bound, Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(buffer, "PNG"):
            raise RuntimeError("Nie udało się odczytać obrazu ze schowka.")
        return windows_words(bytes(buffer.data())), image
    finally:
        uninit_apartment()


def recognize_image(image, parse=recognize_rows):
    words, image = image_words(image)
    return parse(words, grid_guides(image)) if parse is not recognize_rows else parse(words)


class _OcrSignals(QObject):
    done = Signal(object, str)


class OcrWorker(QRunnable):
    """Rozpoznaje obraz poza wątkiem GUI, w którym Qt ustawia inny tryb COM."""

    def __init__(self, image, parser=recognize_rows, *, read_image=None):
        super().__init__()
        self.image = image
        self.parser = parser
        self.read_image = read_image
        self.signals = _OcrSignals()

    def run(self):
        try:
            rows = self.read_image(self.image) if self.read_image else recognize_image(self.image, self.parser)
        except Exception as error:
            self.signals.done.emit(None, f"Nie udało się rozpoznać obrazu lokalnie. {error}")
        else:
            self.signals.done.emit(rows, "" if rows else "OCR nie znalazł czytelnego tekstu.")
        finally:
            self.image = None
