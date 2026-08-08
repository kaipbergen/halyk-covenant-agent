"""Stage 1 — ingestion.

Turns a folder of opaque-hash PDFs into a text corpus plus a machine-readable
page index. Nothing here interprets content.

The one judgement this stage does make is which pages are *not* readable as
text. Some evidentiary tables in this dataset (EBITDA add-backs, KYC ownership
tables, subsidiary security coverage) are embedded as raster images, and at
least one whole document has no extractable text at all. Text extraction
returns cleanly and empty for those, so a text-only pipeline loses them without
raising anything. Flagging low-text pages here is what routes them to the
vision pass in :mod:`covenant_agent.linking`.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path

import pymupdf

from .config import INGEST_INDEX, LOW_TEXT_PAGE_CHARS, RASTER_DPI, TEXT_DIR
from .jsonio import write_json


@dataclass
class PageInfo:
    number: int  # 1-based
    n_chars: int
    n_images: int
    image_area_ratio: float
    low_text: bool  # near-empty text layer -> content is raster/vector, needs vision


@dataclass
class DocInfo:
    doc_id: str  # filename stem, e.g. "028324997d3c"
    filename: str
    n_pages: int
    n_chars: int
    pages: list[PageInfo] = field(default_factory=list)

    @property
    def low_text_pages(self) -> list[int]:
        return [p.number for p in self.pages if p.low_text]


def _image_coverage(page: pymupdf.Page) -> tuple[int, float]:
    """Return (image count, fraction of page area covered by raster images)."""
    page_area = abs(page.rect.get_area()) or 1.0
    covered = sum(abs(pymupdf.Rect(info["bbox"]).get_area()) for info in page.get_image_info())
    return len(page.get_image_info()), min(covered / page_area, 1.0)


def extract_document(pdf_path: Path, text_dir: Path) -> DocInfo:
    """Extract text for one PDF, writing ``<doc_id>.txt`` into *text_dir*."""
    pages: list[PageInfo] = []
    chunks: list[str] = []

    with pymupdf.open(pdf_path) as doc:
        for i, page in enumerate(doc, start=1):
            text = page.get_text("text")
            n_images, area_ratio = _image_coverage(page)
            n_chars = len(text.strip())
            # Note the deliberate absence of an "and has an image" condition:
            # a table drawn as vectors also yields no text and must be caught.
            pages.append(
                PageInfo(i, n_chars, n_images, round(area_ratio, 4), n_chars < LOW_TEXT_PAGE_CHARS)
            )
            chunks.append(f"\n===== PAGE {i} =====\n{text}")

    (text_dir / f"{pdf_path.stem}.txt").write_text("".join(chunks), encoding="utf-8")
    return DocInfo(
        doc_id=pdf_path.stem,
        filename=pdf_path.name,
        n_pages=len(pages),
        n_chars=sum(p.n_chars for p in pages),
        pages=pages,
    )


def rasterize_page(pdf_path: Path, page_number: int, out_path: Path, dpi: int = RASTER_DPI) -> Path:
    """Render one 1-based page to PNG for a vision read. Cached on disk."""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        return out_path
    with pymupdf.open(pdf_path) as doc:
        doc[page_number - 1].get_pixmap(dpi=dpi).save(out_path)
    return out_path


def ingest_corpus(documents_dir: Path, text_dir: Path = TEXT_DIR) -> list[DocInfo]:
    """Extract every PDF under *documents_dir* into *text_dir*."""
    text_dir.mkdir(parents=True, exist_ok=True)
    infos = [extract_document(p, text_dir) for p in sorted(documents_dir.glob("*.pdf"))]
    write_json(INGEST_INDEX, [asdict(d) for d in infos])
    return infos


def load_index() -> list[DocInfo]:
    from .jsonio import read_json

    return [
        DocInfo(
            doc_id=d["doc_id"],
            filename=d["filename"],
            n_pages=d["n_pages"],
            n_chars=d["n_chars"],
            pages=[PageInfo(**p) for p in d["pages"]],
        )
        for d in read_json(INGEST_INDEX)
    ]
