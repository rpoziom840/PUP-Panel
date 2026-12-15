"""Przypisywanie słów OCR do pól arkusza szkoleniowego."""

from collections import defaultdict
import re
from statistics import median

from .local_ocr import IDENTIFIER, MONEY, RecognizedRow, word_lines

HEADERS = {
    "lp": "number", "nr umowy": "reference",
    "numer umowy": "reference", "nr faktury": "reference", "numer faktury": "reference",
    "kwota": "amount", "nazwa szkolenia": "label", "termin szkolenia": "term",
    "uczestnik": "participant", "uczestnicy": "participant", "nazwisko i imię": "participant",
    "imię i nazwisko": "participant", "zapłacono": "paid",
    "planowana data zapłaty": "payment_date", "data planowanej zapłaty": "payment_date",
}
DATE = re.compile(r"(?:\d{2}\.\d{2}\.\d{4}|\d{4}-\d{2}-\d{2})")
REF = re.compile(r"(?=.*\d)(?=.*[A-Za-z/.-])[\w./-]+")
JOINED_REF = re.compile(r"([\w./-]*\d)([A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż]{2,})")
FIELDS = ("reference", "amount", "label", "term", "participant", "payment_date", "paid")
PERSON = re.compile(r"[^\W\d_]+(?:[-'][^\W\d_]+)*(?:\s+[^\W\d_]+(?:[-'][^\W\d_]+)*){1,4}")
PAID_TEXT = {"tak", "nie", "✓", "☑", "☐"}


def clean(value):
    return " ".join(value.casefold().rstrip(".:").split())


def training_rows(words, guides=()):
    lines, height = word_lines(words)
    if not lines:
        return []
    hints = defaultdict(list)
    candidates = []
    for line in lines:
        words = sorted(line, key=lambda word: word.x)
        cells = []
        for word in words:
            previous = cells[-1][-1] if cells else None
            edge = previous.x + previous.width if previous else 0
            if previous is None or word.x - edge > height * 0.75 or any(edge <= x <= word.x for x in guides):
                cells.append([])
            cells[-1].append(word)
        texts = [" ".join(word.text for word in cell) for cell in cells]
        headers = []
        for index, word in enumerate(words):
            field = next((HEADERS[phrase] for size in (3, 2, 1)
                          if (phrase := clean(" ".join(item.text for item in words[index:index + size])))
                          in HEADERS), None)
            if field:
                headers.append((word.x, field))
        if len(headers) >= 2:
            for x, field in headers:
                hints[field].append(x)
            continue
        candidates.append((words, cells, texts))

    evidence = defaultdict(list)
    for _, cells, texts in candidates:
        for index, (cell, text) in enumerate(zip(cells, texts)):
            if DATE.search(text):
                evidence["term"].append(cell[0].x)
            elif MONEY.fullmatch(text.removesuffix(" zł").removesuffix(" PLN")):
                evidence["amount"].append(cell[0].x)
                if index + 1 < len(cells):
                    following = texts[index + 1]
                    if any(ch.isalpha() for ch in following) and not DATE.search(following):
                        evidence["label"].append(cells[index + 1][0].x)
            elif REF.fullmatch(cell[0].text) and not re.fullmatch(r"\d+[.-]\d+", cell[0].text):
                evidence["reference"].append(cell[0].x)
                if len(cell) > 1 and any(ch.isalpha() for ch in cell[1].text):
                    evidence["label"].append(cell[1].x)
                elif index + 1 < len(cells):
                    following = texts[index + 1]
                    if (any(ch.isalpha() for ch in following) and not DATE.search(following)
                            and not MONEY.search(following)):
                        evidence["label"].append(cells[index + 1][0].x)
    anchors = {field: median(points) for field, points in evidence.items()}
    for field, points in hints.items():
        anchors[field] = median(points)
    if "participant" not in anchors:
        person_positions = []
        for _, cells, texts in candidates:
            dates = [cell[0].x for cell, value in zip(cells, texts) if DATE.search(value)]
            label = anchors.get("label")
            boundary = max(dates, default=label if label is not None else float("inf"))
            names = [cell[0].x for cell, value in zip(cells, texts)
                     if cell[0].x > boundary + height and PERSON.fullmatch(value)
                     and clean(value) not in PAID_TEXT]
            if names:
                person_positions.append(names[-1])
        if person_positions:
            anchors["participant"] = median(person_positions)
    bands = sorted((x, field) for field, x in anchors.items())
    def band_for(x):
        if not bands:
            return None
        # Linie ograniczają dopasowanie, również jeśli w danym wierszu brakuje tekstu.
        bounded = [(anchor, field) for anchor, field in bands
                   if not any(min(x, anchor) < guide <= max(x, anchor) for guide in guides)]
        return min(bounded or bands, key=lambda band: abs(band[0] - x))[1]
    records = []
    previous_y = None
    for words, cells, texts in candidates:
        mapped = defaultdict(list)
        uncertain = set()
        for cell, raw in zip(cells, texts):
            first = cell[0]
            key = None
            if DATE.search(raw):
                key = band_for(first.x) if "payment_date" in anchors else "term"
                if key not in ("term", "payment_date"):
                    key = "term"
            elif clean(raw) in PAID_TEXT and first.x > anchors.get("participant", float("inf")) + height:
                key = "paid"
            else:
                match = MONEY.fullmatch(raw.removesuffix(" zł").removesuffix(" PLN"))
                if match:
                    key = "amount"
                    raw = re.sub(r"([,.])\s+", r"\1", match.group()).replace(".", ",")
                elif (joined := JOINED_REF.fullmatch(first.text)) and (
                        "reference" not in anchors or abs(first.x - anchors["reference"]) < height * 2):
                    ref, title = joined.groups()
                    mapped["reference"].append(ref)
                    mapped["label"].append(" ".join((title, *(w.text for w in cell[1:]))))
                    uncertain.update(("reference", "label"))
                    continue
                elif REF.fullmatch(first.text) and (
                        "reference" not in anchors or abs(first.x - anchors["reference"]) < height * 2):
                    mapped["reference"].append(first.text)
                    if len(cell) > 1:
                        mapped["label"].append(" ".join(w.text for w in cell[1:]))
                        uncertain.add("label")
                    continue
                elif bands:
                    key = band_for(first.x)
                    if key == "participant" and not PERSON.fullmatch(raw) and "participant" not in hints:
                        key = "label"
                        uncertain.update(("participant", "label"))
                    if key == "reference" and not IDENTIFIER.fullmatch(raw):
                        key = "label"
                        uncertain.update(("reference", "label"))
                    if key == "amount":
                        key = "label"
                        uncertain.add(key)
                    if key not in hints:
                        uncertain.add(key)
                else:
                    key = "label"
                    uncertain.add(key)
            if key != "number":
                mapped[key].append(raw)
        fields = {field: " ".join(mapped[field]) for field in FIELDS}
        y = median(word.y for word in words)
        continuation = (records and previous_y is not None and y - previous_y <= height * 1.8
                        and fields["label"] and not any(fields[k] for k in FIELDS if k != "label"))
        text = "  |  ".join(texts)
        if continuation:
            previous = records.pop()
            records.append(RecognizedRow(previous.text + "\n" + text, previous.reference,
                                         previous.label + " " + fields["label"], previous.amount,
                                         previous.extra, previous.review | {"label"}))
        else:
            review = uncertain | {key for key in ("reference", "label", "amount") if not fields[key]}
            records.append(RecognizedRow(text, fields["reference"], fields["label"], fields["amount"],
                                         tuple((k, fields[k]) for k in FIELDS if k not in
                                               ("reference", "label", "amount") and fields[k]), frozenset(review)))
        previous_y = y
    return records
