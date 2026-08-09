"""Stage 2 — classify each document and link it to a borrower.

Three traps in this corpus shape the design:

*Account codes hide in stylized headers.* Titles are typeset with letter
spacing that survives extraction as literal spaces ("A C C - 7 8 0 4"), and at
least one document's only account reference is in such a header. Matching
therefore runs against a whitespace-stripped copy of the text.

*Company names are near-duplicates across borrowers* ("Shymkent Refinery
Services JSC" vs "Shymkent Refinery JSC"). Linking by fuzzy name match would
cross-contaminate two borrowers' evidence, so ``account_id`` is the join key and
the canonical name is only ever a corroborating check, matched exactly.

*A document can be relevant without naming an account at all.* The group parent's
consolidated statements carry no account code and name the borrower only in a
segment note. Those are linked in a second pass, by exact canonical-name match
against the names established from the loan agreements.

Superseded material is detected rather than assumed: both an old loan-agreement
revision and an auditor's interim draft are present for some borrowers, each
carrying an explicit in-text notice, and each contradicting the document that
replaced it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field

from .config import DOCUMENTS_DIR, MANIFEST, PAGE_IMAGE_DIR, TEXT_DIR
from .ingest import DocInfo, load_index, rasterize_page
from .jsonio import parse_json, write_json
from .llm import KimiClient, LlmCallFailed
from .vision import read_identity, read_table, render_table

# Document roles the compute stage knows how to consume. Anything else is
# noise, however plausibly it is branded.
ROLES = [
    "loan_agreement",  # governs: Article 6 covenant definitions
    "audit_notes",  # auditor's covenant supplement: adjustments, FX, one-offs
    "agreed_procedures",  # final classification findings, override the ledger
    "kyc_dossier",  # related-party ownership table + threshold
    "treasury_memo",  # ledger corrections held outside the accounting dump
    "group_report",  # parent's consolidated statements
    "borrower_records",  # other borrower-specific financial record; read as evidence
    "decoy",
]

# Any document citing a ledger transaction id is making a statement about a
# specific booked transaction, which no marketing or HR document ever does.
#
# This, rather than the model's judgement, is what promotes a document to
# ``borrower_records``. The role is deliberately absent from the prompt's menu:
# offered as an option it attracted borrower-branded housekeeping manuals, whose
# text then swamped the genuine disclosures they were pooled with. Citing a
# transaction id is a fact about a document, not an opinion about it.
TXN_REFERENCE_RE = re.compile(r"TXN-[A-Za-z0-9]+-\d+")

# An article headed "financial covenants" is what defines the cells we answer,
# so its presence identifies a loan agreement structurally -- more reliably than
# a judgement made from the first pages, since both the governing revision and
# the superseded one open with near-identical boilerplate.
COVENANT_ARTICLE_RE = re.compile(r"Стать[яи]\s+\d+\s*[—–-]\s*[^\n]{0,40}ковенант", re.IGNORECASE)

# Explicit in-text notices that an instance does not govern. The model is asked
# the same question in its own words; this is the floor under that answer, since
# treating a superseded revision as current silently swaps every covenant
# threshold for the previous year's.
SUPERSEDED_MARKERS = (
    "НЕДЕЙСТВУЮЩАЯ РЕДАКЦИЯ",
    "ЗАМЕНЕНА ОКОНЧАТЕЛЬНЫМ",
    "НЕ ЯВЛЯЕТСЯ ОКОНЧАТЕЛЬНОЙ",
    "ПРОЕКТ — ПРОМЕЖУТОЧНАЯ ВЕДОМОСТЬ",
)

# Supersession is announced as a banner at the very top of the document, never
# buried in the body. Scoping the search to the opening matters because covenant
# text legitimately contains phrases that read like disclaimers out of context:
# "Пока Коэффициент долговой нагрузки не превышает 3.00x, указанное ограничение
# Капитальных затрат не применяется" is a conditional carve-out inside a
# *governing* agreement. Matching such a phrase anywhere in the file discarded
# six current agreements and left those borrowers with no covenants at all.
SUPERSEDED_BANNER_CHARS = 1200

CLASSIFY_PROMPT = """Ты классифицируешь документ из архива банка. Верни ТОЛЬКО JSON.

Возможные значения role:
- "loan_agreement" — договор банковского займа с финансовыми ковенантами (Статья 6)
- "audit_notes" — примечания аудитора к финансовой отчётности заёмщика
- "agreed_procedures" — отчёт/ведомость о выполнении согласованных процедур проверки
  классификации операций
- "kyc_dossier" — досье «Знай своего клиента» (KYC), проверка связанных сторон
- "treasury_memo" — служебная записка казначейства заёмщика
- "group_report" — консолидированная отчётность материнской компании группы
- "decoy" — всё остальное (маркетинг, HR, ИТ, хозяйственные и административные
  руководства, пресс-релизы, страховые продления, общие процедуры комплаенса,
  протоколы, инструкции), даже если документ выпущен от имени заёмщика

Поле superseded = true, ТОЛЬКО если в самом тексте есть прямое указание, что этот
экземпляр не действует: недействующая/предыдущая редакция, заменён новой редакцией,
проект/промежуточный рабочий документ, заменённый окончательным отчётом, «НЕ
ПРИМЕНЯЕТСЯ», «не является окончательной позицией». Иначе false.

organisation — название организации, которой посвящён документ, дословно, без изменений.
account_id — идентификатор счёта ровно в том виде, в каком он напечатан в
документе (формат может быть любым), если он указан; иначе null.

Формат ответа:
{"role":"...","superseded":true|false,"organisation":"...","account_id":"<как в документе>"|null}

ДОКУМЕНТ:
"""


@dataclass
class LinkedDoc:
    doc_id: str
    role: str
    superseded: bool
    organisation: str | None
    account_id: str | None
    scenario_id: str | None = None
    account_source: str = ""  # how the account was established
    low_text_pages: list[int] = field(default_factory=list)
    vision_text: dict[str, str] = field(default_factory=dict)  # page number -> read text
    classification_failed: bool = False  # model could not be read; structure only


def _normalise_name(name: str | None) -> str:
    """Canonical form for exact-identity comparison of organisation names.

    Punctuation and case vary between documents and the ledger ("Aktau Holdings
    L.L.P." vs "Aktau Holdings LLP"), but the *words* do not. Deliberately not
    fuzzy: near-duplicate names identify genuinely different borrowers here.
    """
    if not name:
        return ""
    cleaned = re.sub(r"[^\w\s]", "", name.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def accounts_in_text(text: str, known: Iterable[str]) -> list[str]:
    """Find which of the ledger's account identifiers a document mentions.

    Matching is against the identifiers the ledger actually contains rather than
    against a pattern. Account numbering is not guaranteed to share one shape --
    alongside the usual ``ACC-1234`` a borrower may be keyed as ``TELE-4471`` --
    and a regex written around one shape silently finds nothing for the others,
    which loses that borrower's entire document set without raising anything.

    Whitespace is stripped from both sides before comparing, because document
    headers are typeset with letter spacing that survives text extraction as
    literal spaces ("A C C - 7 8 0 4").
    """
    flat = re.sub(r"\s+", "", text)
    hits = {a for a in known if a and re.sub(r"\s+", "", a) in flat}
    # One identifier can be a substring of a longer one; keep only the maximal
    # matches so "ACC-780" never shadows "ACC-7804".
    return sorted(
        a
        for a in hits
        if not any(b != a and re.sub(r"\s+", "", a) in re.sub(r"\s+", "", b) for b in hits)
    )


def _document_head(text: str, limit: int = 3500) -> str:
    """The opening of a document, which is where its type and subject are stated."""
    body = "\n".join(l for l in text.splitlines() if not l.startswith("===== PAGE"))
    return body.strip()[:limit]


def _read_pages_with_vision(client: KimiClient, doc: DocInfo, pages: list[int]) -> dict[str, str]:
    """Read pages whose text layer is empty, returning page number -> text.

    Each page gets two typed reads rather than one free-form transcript: who the
    page belongs to, and any table on it. Both are short enough to be read
    reliably; a single "transcribe this page" call was neither reliable nor
    reproducible (see :mod:`covenant_agent.vision`).
    """
    out: dict[str, str] = {}
    pdf_path = DOCUMENTS_DIR / doc.filename
    for page_no in pages:
        image = rasterize_page(pdf_path, page_no, PAGE_IMAGE_DIR / f"{doc.doc_id}_p{page_no}.png")
        identity = read_identity(client, image)
        table = read_table(client, image)
        parts = [
            identity.get("organisation") or "",
            identity.get("account_id") or "",
            identity.get("doc_title") or "",
            render_table(table),
        ]
        out[str(page_no)] = "\n".join(p for p in parts if p).strip()
    return out


def _classify_one(client: KimiClient, doc: DocInfo, known_accounts: set[str]) -> LinkedDoc:
    text = (TEXT_DIR / f"{doc.doc_id}.txt").read_text(encoding="utf-8")
    vision_text: dict[str, str] = {}

    # A document with no readable text at all still has to be identified, so its
    # pages are transcribed before classification rather than after.
    if doc.n_chars < 200 and doc.n_pages:
        vision_text = _read_pages_with_vision(client, doc, list(range(1, doc.n_pages + 1)))
        text = "\n".join(vision_text.values())

    # A document the model cannot be made to classify must not take the run down
    # with it: the structural rules below still identify loan agreements and
    # transaction-citing records, and the failure is recorded on the document so
    # it shows up in the manifest rather than passing as a confident "decoy".
    classification_failed = False
    try:
        raw = client.chat(
            [{"role": "user", "content": CLASSIFY_PROMPT + _document_head(text)}],
            max_tokens=3000,
            label=f"classify:{doc.doc_id}",
        )
        verdict = parse_json(raw)
    except (LlmCallFailed, ValueError):
        verdict = {"role": "decoy", "superseded": False, "organisation": None}
        classification_failed = True

    role = verdict.get("role") if verdict.get("role") in ROLES else "decoy"
    if COVENANT_ARTICLE_RE.search(text):
        role = "loan_agreement"
    elif role == "decoy" and TXN_REFERENCE_RE.search(text):
        role = "borrower_records"

    banner = _document_head(text, SUPERSEDED_BANNER_CHARS).upper()
    superseded = bool(verdict.get("superseded")) or any(m in banner for m in SUPERSEDED_MARKERS)

    # The account code found in the text outranks the model's echo of it: a
    # regex over whitespace-stripped text cannot hallucinate a digit.
    found = accounts_in_text(text, known_accounts)
    if len(found) == 1:
        account_id, source = found[0], "text"
    elif len(found) > 1:
        # Several accounts named: trust only an unambiguous model pick.
        picked = verdict.get("account_id")
        account_id = picked if picked in found else None
        source = "model-disambiguated" if account_id else "ambiguous"
    else:
        account_id = verdict.get("account_id") or None
        source = "model" if account_id else "none"

    return LinkedDoc(
        doc_id=doc.doc_id,
        role=role,
        superseded=superseded,
        organisation=verdict.get("organisation"),
        account_id=account_id,
        account_source=source,
        low_text_pages=doc.low_text_pages,
        vision_text=vision_text,
        classification_failed=classification_failed,
    )


def build_manifest(client: KimiClient | None = None, workers: int = 8) -> list[LinkedDoc]:
    """Classify every ingested document and link it to a scenario."""
    from .ledger import account_to_scenario

    client = client or KimiClient()
    index = load_index()
    known_accounts = set(account_to_scenario())

    with ThreadPoolExecutor(max_workers=workers) as pool:
        linked = list(pool.map(lambda d: _classify_one(client, d, known_accounts), index))

    _attach_scenarios(linked)

    # Now that roles are known, transcribe the low-text pages of the documents
    # that actually feed a calculation. These are where the EBITDA add-back
    # tables, ownership tables and subsidiary schedules live; skipping them
    # loses data silently rather than loudly.
    by_id = {d.doc_id: d for d in index}
    todo = [
        (doc, [p for p in doc.low_text_pages if str(p) not in doc.vision_text])
        for doc in linked
        if doc.role != "decoy" and doc.scenario_id
    ]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for doc, pages in todo:
            if pages:
                doc.vision_text.update(
                    pool.submit(_read_pages_with_vision, client, by_id[doc.doc_id], pages).result()
                )

    write_json(MANIFEST, [asdict(d) for d in linked])
    return linked


def _attach_scenarios(linked: list[LinkedDoc]) -> None:
    """Resolve account -> scenario, then link account-less docs by exact name.

    The account/scenario correspondence comes from the ledger, which is the only
    place the two identifier spaces meet.
    """
    from .ledger import account_to_scenario

    mapping = account_to_scenario()
    for doc in linked:
        doc.scenario_id = mapping.get(doc.account_id or "")

    # Canonical borrower names, taken only from governing loan agreements.
    canonical: dict[str, str] = {}
    for doc in linked:
        if doc.role == "loan_agreement" and not doc.superseded and doc.scenario_id:
            canonical[_normalise_name(doc.organisation)] = doc.scenario_id

    # Second pass: a group report names its subsidiary but carries no account.
    for doc in linked:
        if doc.scenario_id or doc.role == "decoy":
            continue
        haystack = _normalise_name(
            (TEXT_DIR / f"{doc.doc_id}.txt").read_text(encoding="utf-8")
            + " "
            + " ".join(doc.vision_text.values())
        )
        hits = {sid for name, sid in canonical.items() if name and f" {name} " in f" {haystack} "}
        if len(hits) == 1:
            doc.scenario_id = hits.pop()
            doc.account_source = "canonical-name"


def load_manifest() -> list[LinkedDoc]:
    from .jsonio import read_json

    return [LinkedDoc(**d) for d in read_json(MANIFEST)]


def docs_for(manifest: list[LinkedDoc], scenario_id: str, role: str) -> list[LinkedDoc]:
    """Governing documents of one role for one scenario, superseded ones dropped."""
    return [
        d
        for d in manifest
        if d.scenario_id == scenario_id and d.role == role and not d.superseded
    ]


def document_text(doc: LinkedDoc) -> str:
    """Full text of a document, with vision transcripts spliced in per page."""
    raw = (TEXT_DIR / f"{doc.doc_id}.txt").read_text(encoding="utf-8")
    if not doc.vision_text:
        return raw
    out = []
    for chunk in raw.split("===== PAGE "):
        if not chunk.strip():
            continue
        number = chunk.split("=====")[0].strip()
        out.append("===== PAGE " + chunk)
        if number in doc.vision_text:
            out.append(f"\n[СОДЕРЖИМОЕ СТРАНИЦЫ {number}, ПРОЧИТАННОЕ С ИЗОБРАЖЕНИЯ]\n")
            out.append(doc.vision_text[number])
    return "".join(out)
