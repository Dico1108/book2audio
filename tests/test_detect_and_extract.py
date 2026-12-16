from book2audio.detect import InputKind, detect
from book2audio.extract_epub import extract_epub
from book2audio.extract_pdf import pdf_metadata, pdf_page_texts


def test_detects_epub(sample_epub):
    assert detect(sample_epub) == InputKind.EPUB


def test_detects_text_pdf(text_pdf):
    assert detect(text_pdf) == InputKind.PDF_TEXT


def test_detects_scanned_pdf(scanned_pdf):
    assert detect(scanned_pdf) == InputKind.PDF_SCANNED


def test_detects_txt(tmp_path):
    f = tmp_path / "notes.txt"
    f.write_text("hello", encoding="utf-8")
    assert detect(f) == InputKind.TXT


def test_rejects_unknown_type(tmp_path):
    f = tmp_path / "x.docx"
    f.write_text("x")
    try:
        detect(f)
    except ValueError as exc:
        assert "Unsupported" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_epub_uses_toc_for_chapters(sample_epub):
    book = extract_epub(sample_epub)
    assert book.title == "The Sample Book"
    assert book.author == "Ada Tester"
    assert [c.title for c in book.chapters] == ["Chapter One", "Chapter Two"]
    assert "quiet morning" in book.chapters[0].text
    assert "Nobody expected" in book.chapters[0].text
    assert "By evening" in book.chapters[1].text


def test_text_pdf_pages_extracted(text_pdf):
    pages = pdf_page_texts(text_pdf)
    assert len(pages) == 1
    assert "sample book" in pages[0]


def test_pdf_metadata_falls_back_to_filename(text_pdf):
    title, author = pdf_metadata(text_pdf)
    assert title == "sample text"  # from the filename "sample_text.pdf"
    assert author == ""
