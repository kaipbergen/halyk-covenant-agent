"""Tests for ``ingest.py``'s text extraction and low-text page detection.

This is the stage CLAUDE.md #6 calls the single biggest silent-failure risk
in the project: a page whose content is a raster image or a vector drawing
returns cleanly and *empty* from text extraction, with nothing thrown, so a
text-only pipeline loses it without an error. ``extract_document`` is the
code that has to catch that -- flagging a page ``low_text`` is what routes it
to the vision pass in ``linking.py`` -- and it had no dedicated test file
(DEVLOG 2026-12-16 left it as the explicit next item, since it needed real
PDF fixtures rather than stubs).

Fixtures here are built in-memory with ``pymupdf`` itself -- a blank
document, a real text page, an image-only page, a vector-only page -- so
nothing here touches the network or the real ``agentic-bank-public`` corpus.
"""

from __future__ import annotations

import pymupdf
import pytest

from covenant_agent.ingest import (
    DocInfo,
    extract_document,
    ingest_corpus,
    load_index,
    rasterize_page,
)

LONG_TEXT = (
    "Loan Agreement between Borrower JSC and Lender Bank regarding Covenant "
    "Compliance. Article Six sets out Financial Covenants. Definitions apply "
    "throughout this agreement and govern all subsequent clauses herein."
)


def _red_square_png(size: int = 20) -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, size, size))
    pix.set_rect(pix.irect, (255, 0, 0))
    return pix.tobytes("png")


def _save_pdf(tmp_path, name: str, build):
    doc = pymupdf.open()
    build(doc)
    path = tmp_path / name
    doc.save(path)
    doc.close()
    return path


class TestExtractDocument:
    def test_real_text_page_is_not_flagged_low_text(self, tmp_path):
        def build(doc):
            page = doc.new_page()
            page.insert_textbox(pymupdf.Rect(72, 72, 500, 700), LONG_TEXT, fontsize=11)

        pdf_path = _save_pdf(tmp_path, "text.pdf", build)
        info = extract_document(pdf_path, tmp_path)

        assert info.n_pages == 1
        assert info.low_text_pages == []
        assert info.pages[0].n_chars > 150

    def test_raster_image_page_has_no_text_and_is_flagged(self, tmp_path):
        def build(doc):
            page = doc.new_page()
            page.insert_image(
                pymupdf.Rect(0, 0, page.rect.width, page.rect.height),
                stream=_red_square_png(),
            )

        pdf_path = _save_pdf(tmp_path, "image.pdf", build)
        info = extract_document(pdf_path, tmp_path)

        page_info = info.pages[0]
        assert page_info.n_chars == 0
        assert page_info.low_text is True
        assert info.low_text_pages == [1]
        assert page_info.n_images == 1
        assert page_info.image_area_ratio > 0.0

    def test_vector_only_page_has_no_images_but_is_still_flagged(self, tmp_path):
        """A table drawn as vector lines yields no text *and* no raster image --
        the module docstring calls out that the low-text check deliberately has
        no "and has an image" condition, specifically to catch this case."""

        def build(doc):
            page = doc.new_page()
            page.draw_rect(pymupdf.Rect(0, 0, page.rect.width, page.rect.height), fill=(0, 0, 0))

        pdf_path = _save_pdf(tmp_path, "vector.pdf", build)
        info = extract_document(pdf_path, tmp_path)

        page_info = info.pages[0]
        assert page_info.n_images == 0
        assert page_info.n_chars == 0
        assert page_info.low_text is True

    def test_writes_text_file_with_page_markers(self, tmp_path):
        def build(doc):
            doc.new_page().insert_textbox(pymupdf.Rect(72, 72, 500, 700), "Page one.", fontsize=11)
            doc.new_page().insert_textbox(pymupdf.Rect(72, 72, 500, 700), "Page two.", fontsize=11)

        pdf_path = _save_pdf(tmp_path, "multi.pdf", build)
        info = extract_document(pdf_path, tmp_path)

        written = (tmp_path / f"{pdf_path.stem}.txt").read_text(encoding="utf-8")
        assert "===== PAGE 1 =====" in written
        assert "===== PAGE 2 =====" in written
        assert "Page one." in written
        assert "Page two." in written
        assert info.doc_id == pdf_path.stem
        assert info.filename == pdf_path.name
        assert info.n_chars == sum(p.n_chars for p in info.pages)


class TestRasterizePage:
    def test_renders_a_png(self, tmp_path):
        def build(doc):
            doc.new_page().insert_textbox(pymupdf.Rect(72, 72, 500, 700), "Hello.", fontsize=11)

        pdf_path = _save_pdf(tmp_path, "doc.pdf", build)
        out_path = tmp_path / "out" / "page1.png"

        result = rasterize_page(pdf_path, 1, out_path, dpi=72)

        assert result == out_path
        assert out_path.exists()
        assert out_path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    def test_does_not_re_render_an_existing_file(self, tmp_path):
        def build(doc):
            doc.new_page().insert_textbox(pymupdf.Rect(72, 72, 500, 700), "Hello.", fontsize=11)

        pdf_path = _save_pdf(tmp_path, "doc.pdf", build)
        out_path = tmp_path / "page1.png"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(b"not a real png, just a cache sentinel")

        rasterize_page(pdf_path, 1, out_path, dpi=72)

        assert out_path.read_bytes() == b"not a real png, just a cache sentinel"


class TestIngestCorpusAndIndex:
    def test_ingest_corpus_extracts_every_pdf_and_round_trips_through_load_index(
        self, tmp_path, monkeypatch
    ):
        documents_dir = tmp_path / "documents"
        documents_dir.mkdir()
        text_dir = tmp_path / "text"
        index_path = tmp_path / "ingest_index.json"
        monkeypatch.setattr("covenant_agent.ingest.INGEST_INDEX", index_path)

        def build_a(doc):
            doc.new_page().insert_textbox(pymupdf.Rect(72, 72, 500, 700), LONG_TEXT, fontsize=11)

        doc_a = pymupdf.open()
        build_a(doc_a)
        doc_a.save(documents_dir / "aaa.pdf")
        doc_a.close()

        doc_b = pymupdf.open()
        page_b = doc_b.new_page()
        page_b.insert_image(pymupdf.Rect(0, 0, page_b.rect.width, page_b.rect.height), stream=_red_square_png())
        doc_b.save(documents_dir / "bbb.pdf")
        doc_b.close()

        infos = ingest_corpus(documents_dir, text_dir=text_dir)

        assert [i.doc_id for i in infos] == ["aaa", "bbb"]
        assert index_path.exists()
        assert (text_dir / "aaa.txt").exists()
        assert (text_dir / "bbb.txt").exists()

        loaded = load_index()
        assert [d.doc_id for d in loaded] == ["aaa", "bbb"]
        assert loaded[0].n_pages == 1
        assert loaded[1].low_text_pages == [1]
        assert all(isinstance(d, DocInfo) for d in loaded)
