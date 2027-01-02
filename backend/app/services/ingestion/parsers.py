"""Document → text segments with format-specific citation labels:
PDF   → "s. 5"
Word  → "sekcja: <nagłówek>" / "tabela 2"
Excel → "arkusz Sprzedaż, w. 2–51"
CSV   → "wiersze 2–51"
"""

import csv as csv_module
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from io import BytesIO, StringIO
from itertools import batched, zip_longest
from zipfile import ZipFile

from docx import Document as DocxDocument
from docx.oxml.ns import qn
from openpyxl import load_workbook
from pypdf import PdfReader


class DocumentError(ValueError):
    """The document cannot be processed; the message is Polish and shown to the user as is."""


@dataclass
class ParsedSegment:
    text: str
    page: int  # 1-based ordinal; stable sort key
    location: str  # human-readable citation label, used verbatim in answers


SUPPORTED_EXTENSIONS = (".pdf", ".docx", ".xlsx", ".csv")
LEGACY_EXTENSIONS = (".doc", ".xls")  # known-but-unsupported (old binary Office formats)
MAX_FILENAME_CHARS = 255  # the name goes into the prompt with every fragment of the file

_PDF_MAGIC = b"%PDF-"
_ZIP_MAGIC = b"PK\x03\x04"  # OOXML (.docx/.xlsx) are ZIP archives
_ROWS_PER_SEGMENT = 50  # small enough for a row range to be a useful citation

# Sized for the 1 GiB container that runs ingestion.
MAX_UNPACKED_BYTES = 100 * 1024 * 1024
# python-docx builds the whole XML tree in memory, up to 15 times the size of the file.
MAX_DOCX_XML_BYTES = 20 * 1024 * 1024
MAX_PDF_PAGES = 2000
# Pages with no text can still take seconds each to scan. Checked between pages; pypdf caps one
# page's stream at 75 MB, so a single page cannot run away either.
MAX_PDF_SECONDS = 300
MAX_GRID_SPAN = 63  # Word's column limit; python-docx allocates one entry per spanned column
MAX_DOCX_CELLS = 200_000
MAX_CELLS = 20_000_000  # empty ones too: one stray cell in the last row pads a whole sheet
MAX_TEXT_CHARS = 10_000_000

# The default of 131 072 characters fails a file with one long text cell.
csv_module.field_size_limit(MAX_TEXT_CHARS)


def _ext(filename: str) -> str:
    name = filename.lower()
    dot = name.rfind(".")
    return name[dot:] if dot != -1 else ""


def validate_upload(filename: str, data: bytes) -> str | None:
    """Return a Polish error message if the upload is unacceptable, else None.

    Centralised here so the format allowlist lives next to the parsers it gates.
    """
    if len(filename) > MAX_FILENAME_CHARS:
        return f"Nazwa pliku jest za długa (limit {MAX_FILENAME_CHARS} znaków). Skróć ją."
    ext = _ext(filename)
    if ext in LEGACY_EXTENSIONS:
        return f"Format {ext} nie jest obsługiwany. Zapisz jako .docx/.xlsx i spróbuj ponownie."
    if ext not in SUPPORTED_EXTENSIONS:
        return "Obsługiwane formaty: PDF, Word (.docx), Excel (.xlsx), CSV."
    if ext == ".pdf" and not data.startswith(_PDF_MAGIC):
        return "Plik nie jest prawidłowym PDF-em."
    if ext in (".docx", ".xlsx") and not data.startswith(_ZIP_MAGIC):
        return f"Plik nie jest prawidłowym {ext} (uszkodzony lub w starym formacie binarnym)."
    return None  # CSV has no signature to check


def _check_text_size(chars: int) -> None:
    if chars > MAX_TEXT_CHARS:
        raise DocumentError("Dokument zawiera zbyt dużo tekstu. Podziel go na mniejsze pliki.")


def _check_unpacked_size(ext: str, data: bytes) -> None:
    """The declared sizes can be trusted: zipfile never reads past them."""
    with ZipFile(BytesIO(data)) as archive:
        members = archive.infolist()
    xml = sum(m.file_size for m in members if m.filename.lower().endswith(".xml"))
    if sum(m.file_size for m in members) > MAX_UNPACKED_BYTES or (
        ext == ".docx" and xml > MAX_DOCX_XML_BYTES
    ):
        raise DocumentError("Plik po rozpakowaniu jest zbyt duży. Podziel go na mniejsze.")


def parse_pdf(data: bytes) -> list[ParsedSegment]:
    """Per-page text via pypdf."""
    reader = PdfReader(BytesIO(data))
    # Many PDFs are encrypted only against editing and open with an empty password.
    if reader.is_encrypted and not reader.decrypt(""):
        raise DocumentError("PDF jest chroniony hasłem. Zdejmij hasło i wgraj plik ponownie.")
    if len(reader.pages) > MAX_PDF_PAGES:
        raise DocumentError(f"PDF ma więcej niż {MAX_PDF_PAGES} stron. Podziel go na mniejsze.")
    segments: list[ParsedSegment] = []
    chars = 0
    deadline = time.monotonic() + MAX_PDF_SECONDS
    for i, page in enumerate(reader.pages, start=1):
        if time.monotonic() > deadline:
            raise DocumentError("Przetwarzanie PDF trwa zbyt długo. Podziel go na mniejsze.")
        text = (page.extract_text() or "").strip()
        chars += len(text)
        _check_text_size(chars)
        segments.append(ParsedSegment(text=text, page=i, location=f"s. {i}"))
    return segments


def parse_docx(data: bytes) -> list[ParsedSegment]:
    """Split on heading paragraphs; tables become their own segments."""
    doc = DocxDocument(BytesIO(data))
    segments: list[ParsedSegment] = []
    section_no = 0
    heading = "wprowadzenie"
    buffer: list[str] = []

    def flush() -> None:
        nonlocal section_no, buffer
        text = "\n".join(buffer).strip()
        if text:
            section_no += 1
            segments.append(
                ParsedSegment(text=text, page=section_no, location=f"sekcja: {heading}")
            )
        buffer = []

    for para in doc.paragraphs:
        txt = para.text.strip()
        if not txt:
            continue
        style = (para.style.name or "").lower() if para.style else ""
        if style.startswith("heading") or style.startswith("title") or style.startswith("nagłówek"):
            flush()  # close out the previous section before switching heading
            heading = txt[:60]
        else:
            buffer.append(txt)
    flush()

    too_wide = DocumentError("Tabela w dokumencie jest zbyt duża. Podziel ją na mniejsze.")
    if any(
        int(span.get(qn("w:val"), "1")) > MAX_GRID_SPAN
        for span in doc.element.iter(qn("w:gridSpan"))
    ):
        raise too_wide

    chars = cell_count = 0
    for ti, table in enumerate(doc.tables, start=1):
        rows: list[str] = []
        for row in table.rows:
            cells: list[str] = []
            previous = None
            for cell in row.cells:
                cell_count += 1
                if cell_count > MAX_DOCX_CELLS:
                    raise too_wide
                if cell._tc is previous:  # a merged cell comes back once per column it spans
                    continue
                previous = cell._tc
                cells.append(cell.text.strip())
                chars += len(cells[-1])
                _check_text_size(chars)
            if any(cells):
                rows.append(" | ".join(cells))
        if rows:
            section_no += 1
            segments.append(
                ParsedSegment(text="\n".join(rows), page=section_no, location=f"tabela {ti}")
            )
    return segments


def _render_rows(header: list[str], rows: list[list[str]]) -> str:
    """Render rows as "Kolumna: wartość | …" lines, so each value keeps its column name.

    A value beyond the header's width, or under an empty header cell, is kept without a name:
    a title row above the real header must not cost the columns to its right.
    """
    lines: list[str] = []
    for row in rows:
        pairs = [
            f"{h}: {v}" if h.strip() else v
            for h, v in zip_longest(header, row, fillvalue="")
            if v.strip()
        ]
        if pairs:
            lines.append(" | ".join(pairs))
    return "\n".join(lines).strip()


def _segments_from_rows(sheets: Iterable[tuple[str, Iterable[Sequence]]]) -> list[ParsedSegment]:
    """One segment per row-window; each sheet is (label, rows) and its first row is the header."""
    segments: list[ParsedSegment] = []
    cells = chars = 0
    for label, rows in sheets:
        rows = iter(rows)
        header = _as_text(next(rows, ()))
        first = 2  # 1-based, after the header
        for window in batched(rows, _ROWS_PER_SEGMENT):
            lines: list[list[str]] = []
            for row in window:
                cells += len(row) or 1
                if cells > MAX_CELLS:
                    raise DocumentError(
                        "Arkusz ma zbyt wiele komórek. Usuń puste wiersze i kolumny "
                        "albo podziel plik na mniejsze."
                    )
                values = _as_text(row)
                # Counted before rendering: a repeated long header or shared string takes no
                # memory until the rows are joined into text.
                chars += sum(
                    len(h) + len(v)
                    for h, v in zip_longest(header, values, fillvalue="")
                    if v.strip()
                )
                _check_text_size(chars)
                lines.append(values)
            text = _render_rows(header, lines)
            if text:
                loc = f"{label} {first}–{first + len(window) - 1}"
                segments.append(ParsedSegment(text=text, page=len(segments) + 1, location=loc))
            first += len(window)
        if first == 2 and any(h.strip() for h in header):  # the only row is data, not a header
            text = " | ".join(h for h in header if h.strip())
            segments.append(ParsedSegment(text=text, page=len(segments) + 1, location=f"{label} 1"))
    return segments


def _as_text(row: Sequence) -> list[str]:
    return ["" if c is None else str(c) for c in row]


def parse_xlsx(data: bytes) -> list[ParsedSegment]:
    """Excel → one segment per sheet per row-window; location = "arkusz <name>, w. a–b"."""
    wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
    try:
        return _segments_from_rows(
            (f"arkusz {ws.title}, w.", ws.iter_rows(values_only=True)) for ws in wb.worksheets
        )
    finally:
        wb.close()


def _decode_csv(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1250", errors="replace")  # what Excel writes on Polish Windows


def parse_csv(data: bytes) -> list[ParsedSegment]:
    """CSV → one segment per row-window; delimiter sniffed (comma/semicolon/tab)."""
    text_data = _decode_csv(data)
    try:
        dialect: type[csv_module.Dialect] | csv_module.Dialect = csv_module.Sniffer().sniff(
            text_data[:2048], delimiters=",;\t"
        )
    except csv_module.Error:
        dialect = csv_module.excel
    return _segments_from_rows([("wiersze", csv_module.reader(StringIO(text_data), dialect))])


def parse_document(filename: str, data: bytes) -> list[ParsedSegment]:
    """Dispatch by extension. validate_upload must be called first."""
    ext = _ext(filename)
    parsers = {".pdf": parse_pdf, ".docx": parse_docx, ".xlsx": parse_xlsx, ".csv": parse_csv}
    if ext not in parsers:
        raise ValueError(f"Unsupported file type: {ext or filename!r}")
    try:
        if ext in (".docx", ".xlsx"):
            _check_unpacked_size(ext, data)
        segments = parsers[ext](data)
    except DocumentError:
        raise
    except Exception as exc:  # the libraries' own errors are English and name internals
        raise DocumentError("Nie można odczytać pliku. Może być uszkodzony.") from exc
    for segment in segments:
        # Postgres cannot store NUL in text or JSON, and a saved answer quotes this text.
        segment.text = segment.text.replace("\x00", "")
    return segments
