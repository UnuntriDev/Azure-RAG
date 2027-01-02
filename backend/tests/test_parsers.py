"""Tests for upload validation and the document parsers."""

import csv
import io
import zipfile

import pytest
from docx import Document as DocxDocument
from docx.oxml.ns import qn
from openpyxl import Workbook

from app.services.ingestion import parsers
from app.services.ingestion.parsers import (
    DocumentError,
    _ext,
    _render_rows,
    parse_csv,
    parse_document,
    parse_pdf,
    validate_upload,
)

# ── _ext ──


class TestExt:
    def test_pdf(self):
        assert _ext("report.PDF") == ".pdf"

    def test_dotless(self):
        assert _ext("README") == ""

    def test_nested_dots(self):
        assert _ext("archive.tar.gz") == ".gz"

    def test_docx(self):
        assert _ext("My File.DOCX") == ".docx"


# ── validate_upload ──


class TestValidateUpload:
    def test_valid_pdf(self):
        assert validate_upload("doc.pdf", b"%PDF-1.7 content") is None

    def test_valid_csv(self):
        assert validate_upload("data.csv", b"a,b,c\n1,2,3") is None

    def test_valid_docx(self):
        assert validate_upload("doc.docx", b"PK\x03\x04 rest") is None

    def test_valid_xlsx(self):
        assert validate_upload("data.xlsx", b"PK\x03\x04 rest") is None

    def test_name_length(self):
        assert validate_upload("a" * 251 + ".csv", b"a,b") is None
        assert "za długa" in validate_upload("a" * 252 + ".csv", b"a,b")

    def test_unsupported_extension(self):
        err = validate_upload("image.png", b"PNG data")
        assert err is not None
        assert "Obsługiwane formaty" in err

    def test_legacy_doc(self):
        err = validate_upload("old.doc", b"\xd0\xcf\x11\xe0")
        assert err is not None
        assert ".docx" in err

    def test_legacy_xls(self):
        err = validate_upload("old.xls", b"\xd0\xcf\x11\xe0")
        assert err is not None
        assert ".xlsx" in err

    def test_pdf_bad_magic(self):
        err = validate_upload("fake.pdf", b"NOT A PDF")
        assert err is not None
        assert "PDF" in err

    def test_docx_bad_magic(self):
        err = validate_upload("fake.docx", b"NOT A ZIP")
        assert err is not None
        assert "uszkodzony" in err

    def test_empty_filename(self):
        err = validate_upload("", b"data")
        assert err is not None


# ── _render_rows ──


class TestRenderRows:
    def test_basic(self):
        result = _render_rows(["Name", "Age"], [["Alice", "30"], ["Bob", "25"]])
        assert "Name: Alice" in result
        assert "Age: 30" in result
        assert "Name: Bob" in result

    def test_empty_values_skipped(self):
        result = _render_rows(["A", "B"], [["val", "  "]])
        assert "A: val" in result
        assert "B:" not in result

    def test_empty_rows(self):
        result = _render_rows(["A"], [])
        assert result == ""


# ── parse_csv ──


class TestParseCsv:
    def test_simple(self):
        data = b"Imie,Wiek\nAlice,30\nBob,25"
        segments = parse_csv(data)
        assert len(segments) >= 1
        assert segments[0].page == 1
        assert "wiersze" in segments[0].location
        assert "Imie: Alice" in segments[0].text

    def test_semicolon_delimiter(self):
        data = b"A;B\n1;2\n3;4"
        segments = parse_csv(data)
        assert len(segments) >= 1
        assert "A: 1" in segments[0].text

    @pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "cp1250"])
    def test_polish_letters_in_every_excel_encoding(self, encoding):
        segments = parse_csv("Miasto;Opis\nŁódź;zażółć gęślą jaźń".encode(encoding))
        assert segments[0].text == "Miasto: Łódź | Opis: zażółć gęślą jaźń"

    def test_empty_csv(self):
        segments = parse_csv(b"")
        assert segments == []

    def test_single_row_is_data_not_a_header(self):
        segments = parse_csv(b"A,B,C\n")
        assert [(s.text, s.location) for s in segments] == [("A | B | C", "wiersze 1")]

    def test_title_row_above_the_header_costs_no_columns(self):
        segments = parse_csv(b"Raport 2024\nImie,Wiek\nAla,30\n")
        assert segments[0].text == "Raport 2024: Imie | Wiek\nRaport 2024: Ala | 30"

    def test_one_very_long_cell(self):
        segments = parse_csv(b"Opis\n" + b"x" * 200_000 + b"\n")
        assert len(segments[0].text) > 200_000


# ── parse_pdf ──


class TestParsePdf:
    def test_real_minimal_pdf(self):
        pdf_bytes = _make_minimal_pdf("Hello World")
        segments = parse_pdf(pdf_bytes)
        assert len(segments) == 1
        assert "Hello" in segments[0].text
        assert segments[0].page == 1
        assert segments[0].location == "s. 1"


# ── parse_document dispatch ──


class TestParseDocument:
    def test_csv_dispatch(self):
        data = b"X,Y\n1,2"
        segments = parse_document("file.csv", data)
        assert len(segments) >= 1

    def test_unsupported_raises(self):
        with pytest.raises(ValueError, match="Unsupported"):
            parse_document("file.xyz", b"data")


# ── limits ──


def _make_minimal_pdf(text: str) -> bytes:
    """Create a minimal valid single-page PDF with the given text."""
    content = f"BT /F1 12 Tf 100 700 Td ({text}) Tj ET"
    content_length = len(content)
    return (
        f"%PDF-1.0\n"
        f"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
        f"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
        f"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]"
        f"/Contents 4 0 R/Resources<</Font<</F1<</Type/Font/Subtype/Type1"
        f"/BaseFont/Helvetica>>>>>>>>endobj\n"
        f"4 0 obj<</Length {content_length}>>\nstream\n{content}\nendstream\nendobj\n"
        f"xref\n0 5\n"
        f"0000000000 65535 f \n"
        f"0000000009 00000 n \n"
        f"0000000058 00000 n \n"
        f"0000000115 00000 n \n"
        f"0000000316 00000 n \n"
        f"trailer<</Size 5/Root 1 0 R>>\n"
        f"startxref\n416\n%%EOF"
    ).encode()


def _xlsx(rows) -> bytes:
    wb = Workbook()
    for row in rows:
        wb.active.append(row)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _docx_with_table(rows: int, text: str) -> bytes:
    doc = DocxDocument()
    table = doc.add_table(rows=rows, cols=2)
    for row in table.rows:
        row.cells[0].text = text
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _csv(rows) -> bytes:
    out = io.StringIO()
    csv.writer(out).writerows(rows)
    return out.getvalue().encode()


class TestLimits:
    @pytest.mark.parametrize("ext", [".docx", ".xlsx"])
    def test_zip_bomb_is_rejected_before_parsing(self, ext, monkeypatch):
        monkeypatch.setattr(parsers, "MAX_UNPACKED_BYTES", 1_000_000)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("bomb.bin", b"0" * 1_000_001)
        assert len(out.getvalue()) < 10_000
        with pytest.raises(DocumentError, match="po rozpakowaniu"):
            parse_document(f"bomb{ext}", out.getvalue())

    def test_docx_has_a_lower_limit_for_xml(self, monkeypatch):
        monkeypatch.setattr(parsers, "MAX_DOCX_XML_BYTES", 1000)
        with pytest.raises(DocumentError, match="po rozpakowaniu"):
            parse_document("a.docx", _docx_with_table(1, "x"))

    def test_pdf_pages(self, monkeypatch):
        monkeypatch.setattr(parsers, "MAX_PDF_PAGES", 0)
        with pytest.raises(DocumentError, match="stron"):
            parse_pdf(_make_minimal_pdf("x"))

    def test_pdf_that_takes_too_long(self, monkeypatch):
        monkeypatch.setattr(parsers, "MAX_PDF_SECONDS", -1)
        with pytest.raises(DocumentError, match="zbyt długo"):
            parse_pdf(_make_minimal_pdf("x"))

    def test_cell_spanning_millions_of_columns_is_rejected_before_it_is_expanded(self):
        doc = DocxDocument()
        cell = doc.add_table(rows=1, cols=1).rows[0].cells[0]
        span = cell._tc.get_or_add_tcPr().get_or_add_gridSpan()
        span.set(qn("w:val"), "2000000000")
        out = io.BytesIO()
        doc.save(out)
        with pytest.raises(DocumentError, match="Tabela"):
            parse_document("a.docx", out.getvalue())

    def test_docx_cells(self, monkeypatch):
        monkeypatch.setattr(parsers, "MAX_DOCX_CELLS", 5)
        with pytest.raises(DocumentError, match="Tabela"):
            parse_document("a.docx", _docx_with_table(10, "x"))

    def test_empty_cells_count_too(self, monkeypatch):
        monkeypatch.setattr(parsers, "MAX_CELLS", 100)
        with pytest.raises(DocumentError, match="komórek"):
            parse_document("a.xlsx", _xlsx([["a", "b"]] + [[None, None]] * 60 + [["x", "y"]]))

    @pytest.mark.parametrize(
        ("name", "data"),
        [
            ("a.csv", _csv([["h" * 500]] + [["x"]] * 10)),
            ("a.xlsx", _xlsx([["h" * 500]] + [["x"]] * 10)),
            ("a.docx", _docx_with_table(10, "x" * 200)),
            ("a.pdf", _make_minimal_pdf("Hello World")),
        ],
        ids=["csv", "xlsx", "docx", "pdf"],  # pytest would put the file bytes in the test name
    )
    def test_extracted_text(self, monkeypatch, name, data):
        monkeypatch.setattr(parsers, "MAX_TEXT_CHARS", 10)
        with pytest.raises(DocumentError, match="zbyt dużo tekstu"):
            parse_document(name, data)


def test_nul_characters_are_removed():
    """Postgres refuses NUL in JSON, so an answer quoting such a fragment could not be saved."""
    assert parse_document("a.csv", b"h\nab\x00cd\n")[0].text == "h: abcd"


def test_row_ranges_continue_across_windows():
    rows = [["h"]] + [[str(i)] for i in range(2, 62)]
    assert [s.location for s in parse_document("a.csv", _csv(rows))] == [
        "wiersze 2–51",
        "wiersze 52–61",
    ]
    assert [s.location for s in parse_document("a.xlsx", _xlsx(rows))] == [
        "arkusz Sheet, w. 2–51",
        "arkusz Sheet, w. 52–61",
    ]


def test_merged_word_cell_is_read_once():
    doc = DocxDocument()
    table = doc.add_table(rows=1, cols=3)
    table.cell(0, 0).merge(table.cell(0, 1)).text = "Suma"
    table.cell(0, 2).text = "30"
    buf = io.BytesIO()
    doc.save(buf)
    assert parse_document("t.docx", buf.getvalue())[0].text == "Suma | 30"


def test_password_protected_pdf_is_named_as_such():
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.encrypt("tajne")
    buf = io.BytesIO()
    writer.write(buf)
    with pytest.raises(DocumentError, match="chroniony hasłem"):
        parse_document("t.pdf", buf.getvalue())


def test_damaged_file_gives_a_polish_message_without_internals():
    with pytest.raises(DocumentError, match="Nie można odczytać pliku") as error:
        parse_document("t.xlsx", b"PK\x03\x04 this is not a zip archive")
    assert "zip" not in str(error.value).lower()
