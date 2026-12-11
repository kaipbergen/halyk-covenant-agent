"""Tests for ``linking._classify_one``'s structural override rules.

The model's verdict is never trusted outright: a handful of regex-based
checks outrank it, specifically *because* the model gets them wrong on this
corpus (see ``linking.py``'s module docstring and the ``COVENANT_ARTICLE_RE``
/ ``SUPERSEDED_MARKERS`` / ``TXN_REFERENCE_RE`` comments). These checks are
pure text logic with no LLM involved once the model's raw response is in
hand, so they are pinned down here the same way DEVLOG 2026-12-09 pinned down
``accounts_in_text`` and ``_normalise_name`` -- this was the item left open
on that session's "ideas for next time" list.

Each test drives ``_classify_one`` with a stub client (no network, no cache)
and a document body written to a monkeypatched ``TEXT_DIR``.
"""

from __future__ import annotations

import json

import pytest

from covenant_agent.ingest import DocInfo
from covenant_agent.linking import SUPERSEDED_BANNER_CHARS, _classify_one
from covenant_agent.llm import LlmCallFailed


class StubClient:
    """Fakes just the surface ``_classify_one`` calls: ``.chat(...)``."""

    def __init__(self, response: dict | None = None, raises: Exception | None = None):
        self._response = response
        self._raises = raises

    def chat(self, messages, max_tokens, label):
        if self._raises is not None:
            raise self._raises
        return json.dumps(self._response)


def _write_doc(tmp_path, monkeypatch, text: str, doc_id: str = "doc1") -> DocInfo:
    monkeypatch.setattr("covenant_agent.linking.TEXT_DIR", tmp_path)
    (tmp_path / f"{doc_id}.txt").write_text(text, encoding="utf-8")
    # n_chars is reported as comfortably >= 200 regardless of the fixture
    # text's real length, so the vision-read-for-unreadable-document branch
    # is always skipped -- these tests are about the text-based override
    # rules, not the vision fallback, and that branch would otherwise try to
    # rasterize a PDF that doesn't exist on disk.
    return DocInfo(doc_id=doc_id, filename=f"{doc_id}.pdf", n_pages=1, n_chars=500, pages=[])


class TestCovenantArticleOverride:
    def test_covenant_article_promotes_model_decoy_verdict_to_loan_agreement(
        self, tmp_path, monkeypatch
    ):
        text = (
            "Статья 6 — Финансовые ковенанты\n\n"
            "6.1 Заёмщик обязуется поддерживать..."
        )
        doc = _write_doc(tmp_path, monkeypatch, text)
        client = StubClient({"role": "decoy", "superseded": False, "organisation": None})

        result = _classify_one(client, doc, known_accounts=set())

        assert result.role == "loan_agreement"

    def test_without_the_article_the_models_decoy_verdict_stands(self, tmp_path, monkeypatch):
        text = "Marketing brand guide for internal use only."
        doc = _write_doc(tmp_path, monkeypatch, text)
        client = StubClient({"role": "decoy", "superseded": False, "organisation": None})

        result = _classify_one(client, doc, known_accounts=set())

        assert result.role == "decoy"


class TestTxnReferencePromotion:
    def test_txn_reference_promotes_decoy_to_borrower_records(self, tmp_path, monkeypatch):
        text = "Служебная записка: операция TXN-P7-0033 фактическая сумма $486,204.19."
        doc = _write_doc(tmp_path, monkeypatch, text)
        client = StubClient({"role": "decoy", "superseded": False, "organisation": None})

        result = _classify_one(client, doc, known_accounts=set())

        assert result.role == "borrower_records"

    def test_covenant_article_takes_priority_over_txn_reference(self, tmp_path, monkeypatch):
        # A document could in principle match both structural rules; the
        # covenant-article check runs first (elif), so it must win.
        text = (
            "Статья 6 — Финансовые ковенанты\n\n"
            "см. также операцию TXN-P7-0033 для сверки."
        )
        doc = _write_doc(tmp_path, monkeypatch, text)
        client = StubClient({"role": "decoy", "superseded": False, "organisation": None})

        result = _classify_one(client, doc, known_accounts=set())

        assert result.role == "loan_agreement"

    def test_txn_reference_does_not_override_a_non_decoy_model_verdict(self, tmp_path, monkeypatch):
        # The promotion only ever applies to a model verdict of "decoy" --
        # it must not clobber a role the model already assigned confidently.
        text = "Операция TXN-P7-0033 упомянута в досье KYC."
        doc = _write_doc(tmp_path, monkeypatch, text)
        client = StubClient({"role": "kyc_dossier", "superseded": False, "organisation": None})

        result = _classify_one(client, doc, known_accounts=set())

        assert result.role == "kyc_dossier"


class TestSupersededDetection:
    def test_banner_marker_detected_even_when_model_misses_it(self, tmp_path, monkeypatch):
        text = "НЕДЕЙСТВУЮЩАЯ РЕДАКЦИЯ (2023 г.). Заменена новой редакцией.\n\nДоговор займа..."
        doc = _write_doc(tmp_path, monkeypatch, text)
        client = StubClient({"role": "loan_agreement", "superseded": False, "organisation": None})

        result = _classify_one(client, doc, known_accounts=set())

        assert result.superseded is True

    def test_model_superseded_true_is_honoured_without_a_banner(self, tmp_path, monkeypatch):
        text = "Договор займа, обычный текст без явных маркеров."
        doc = _write_doc(tmp_path, monkeypatch, text)
        client = StubClient({"role": "loan_agreement", "superseded": True, "organisation": None})

        result = _classify_one(client, doc, known_accounts=set())

        assert result.superseded is True

    def test_marker_outside_the_opening_banner_window_is_not_detected(self, tmp_path, monkeypatch):
        # Supersession notices are a banner at the very top; the same phrase
        # appearing deep in the body (e.g. a conditional carve-out clause
        # that happens to share wording) must NOT flip a governing document
        # to superseded -- this is the exact regression the module docstring
        # warns about ("discarded six current agreements").
        padding = "x" * (SUPERSEDED_BANNER_CHARS + 200)
        text = f"Действующий договор займа.\n{padding}\nЗАМЕНЕНА ОКОНЧАТЕЛЬНЫМ отчётом."
        doc = _write_doc(tmp_path, monkeypatch, text)
        client = StubClient({"role": "loan_agreement", "superseded": False, "organisation": None})

        result = _classify_one(client, doc, known_accounts=set())

        assert result.superseded is False


class TestAccountDisambiguation:
    def test_single_account_found_in_text_outranks_the_models_own_account_id(
        self, tmp_path, monkeypatch
    ):
        text = "Выписка по счёту ACC-7801 за отчётный период."
        doc = _write_doc(tmp_path, monkeypatch, text)
        client = StubClient({"role": "audit_notes", "superseded": False, "account_id": "ACC-9999"})

        result = _classify_one(client, doc, known_accounts={"ACC-7801", "ACC-7802"})

        assert result.account_id == "ACC-7801"
        assert result.account_source == "text"

    def test_multiple_accounts_found_use_models_valid_disambiguation(self, tmp_path, monkeypatch):
        text = "Перевод средств между ACC-7801 и ACC-7802 в этом периоде."
        doc = _write_doc(tmp_path, monkeypatch, text)
        client = StubClient({"role": "audit_notes", "superseded": False, "account_id": "ACC-7802"})

        result = _classify_one(client, doc, known_accounts={"ACC-7801", "ACC-7802"})

        assert result.account_id == "ACC-7802"
        assert result.account_source == "model-disambiguated"

    def test_multiple_accounts_found_with_invalid_model_pick_is_ambiguous(
        self, tmp_path, monkeypatch
    ):
        text = "Перевод средств между ACC-7801 и ACC-7802 в этом периоде."
        doc = _write_doc(tmp_path, monkeypatch, text)
        client = StubClient({"role": "audit_notes", "superseded": False, "account_id": "ACC-9999"})

        result = _classify_one(client, doc, known_accounts={"ACC-7801", "ACC-7802"})

        assert result.account_id is None
        assert result.account_source == "ambiguous"

    def test_no_account_found_in_text_falls_back_to_the_models_account_id(
        self, tmp_path, monkeypatch
    ):
        text = "Документ не содержит номер счёта в обычном виде."
        doc = _write_doc(tmp_path, monkeypatch, text)
        client = StubClient({"role": "audit_notes", "superseded": False, "account_id": "ACC-7801"})

        result = _classify_one(client, doc, known_accounts={"ACC-7801", "ACC-7802"})

        assert result.account_id == "ACC-7801"
        assert result.account_source == "model"

    def test_no_account_anywhere_is_none_with_source_none(self, tmp_path, monkeypatch):
        text = "Документ не содержит номер счёта в обычном виде."
        doc = _write_doc(tmp_path, monkeypatch, text)
        client = StubClient({"role": "audit_notes", "superseded": False, "account_id": None})

        result = _classify_one(client, doc, known_accounts={"ACC-7801", "ACC-7802"})

        assert result.account_id is None
        assert result.account_source == "none"


class TestClassificationFailure:
    def test_llm_failure_still_applies_structural_rules_and_flags_the_failure(
        self, tmp_path, monkeypatch
    ):
        # A document the model can't be made to answer for must not be
        # silently reported as a confident "decoy": the structural rules
        # still run on raw text, and the failure is recorded rather than
        # hidden.
        text = "Статья 6 — Финансовые ковенанты\n\n6.1 ..."
        doc = _write_doc(tmp_path, monkeypatch, text)
        client = StubClient(raises=LlmCallFailed("classify:doc1", 3, 3, "boom"))

        result = _classify_one(client, doc, known_accounts=set())

        assert result.classification_failed is True
        assert result.role == "loan_agreement"

    def test_unparseable_response_is_treated_the_same_as_a_failed_call(self, tmp_path, monkeypatch):
        text = "Marketing brand guide, nothing covenant-related here."
        doc = _write_doc(tmp_path, monkeypatch, text)
        client = StubClient()
        client.chat = lambda messages, max_tokens, label: "not json at all {{{"

        result = _classify_one(client, doc, known_accounts=set())

        assert result.classification_failed is True
        assert result.role == "decoy"
