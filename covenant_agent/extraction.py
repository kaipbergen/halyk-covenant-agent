"""Stage 3 and 4 — read each borrower's governing documents into structured facts.

Four focused readers, one per document role, each returning short typed JSON:

``read_covenants``     Article 6 -> one spec per clause: what to measure, which
                       way the limit runs, the threshold, and any condition that
                       gates whether the clause applies at all.
``read_kyc``           the ownership table and its threshold -> which
                       counterparties count as related parties, plus (where
                       disclosed) which subsidiaries sit outside the security
                       perimeter.
``read_adjustments``   the auditor's covenant supplement, the final agreed-
                       procedures report and any treasury memo -> the
                       reclassifications, period exclusions, corrected amounts,
                       settled-USD figures and disclosed off-ledger obligations
                       that the ledger alone does not show.
``read_group_figures`` the parent's consolidated report -> group-level totals.

The covenant reader is asked for a *formula*, not a number: it names the
quantities involved and :mod:`covenant_agent.formula` does the arithmetic. Every
formula is validated against the quantity catalogue before it is accepted, so a
clause referring to something the pipeline cannot compute fails here, loudly,
instead of producing a confident wrong figure at the end.
"""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor

from .config import FACTS
from .formula import FormulaError, names_used
from .jsonio import parse_json, write_json
from .linking import LinkedDoc, docs_for, document_text, load_manifest
from .llm import KimiClient
from .metrics import ALL_CATEGORIES, quantity_catalogue

COVENANT_PROMPT = """Прочитай статью о финансовых ковенантах кредитного договора.
Верни ТОЛЬКО JSON, без пояснений.

Опиши КАЖДЫЙ пункт статьи, сколько бы их ни было. Номера пунктов бери ровно
такими, как они напечатаны (например 6.1, 6.4 или 5.2) — не переименовывай их
и не пропускай ни одного.

metric — формула из перечисленных ниже величин. Разрешены только: имена величин,
числа, + - * / ( ) и функции max(...) / min(...). Никаких других слов.
direction — "max", если ковенант устанавливает верхнюю границу («не превышал»),
            "min", если нижнюю («не менее», «не ниже»).
threshold — числовой порог без разделителей и знака валюты.
unit — "usd" для денежных сумм, "ratio" для коэффициентов и долей.
applies_if — формула-условие, если обязательство возникает или снимается в
             зависимости от неё. Это ОБЯЗАТЕЛЬНО заполняется, когда пункт
             построен как «Если <условие>, то Заёмщик обязуется...» или когда
             сказано «пока <условие>, ограничение не применяется»,
             «применяется только при условии, что...». Условие относится к
             применимости пункта, а не к самому измеряемому показателю: сам
             показатель всё равно указывается в metric. Если условие не
             выражается доступными величинами, всё равно запиши его формулой из
             тех величин, которые ему соответствуют. Иначе null.
applies_if_operator — ">", ">=", "<", "<=" или null.
applies_if_value — число или null.
single_transaction_test — true, если ковенант по своей природе решается одной
             операцией; false для коэффициентных и агрегатных тестов.
quote — дословная цитата определения показателя из договора, не более 30 слов.

Величины с префиксом GROUP_ относятся ИСКЛЮЧИТЕЛЬНО к консолидированным
показателям Группы по отчётности материнской компании. Если ковенант измеряет
показатель самого Заёмщика, не используй GROUP_-величины, даже если подходящей
величины в списке нет.

ДОСТУПНЫЕ ВЕЛИЧИНЫ:
{catalogue}

Формат:
{{"covenants":[{{"clause":"6.1","metric":"CAPEX / (OPERATING_EXPENSES + LEASE_RENT)",
"direction":"max","threshold":0.42,"unit":"ratio","applies_if":null,
"applies_if_operator":null,"applies_if_value":null,
"single_transaction_test":false,"quote":"..."}}]}}

СТАТЬЯ:
{article}"""

KYC_PROMPT = """Прочитай досье KYC. Верни ТОЛЬКО JSON, без пояснений.

ownership — таблица долей участия Группы в организациях-контрагентах.
ownership_threshold_percent — порог из правила под таблицей (например 25.0).
ownership_comparator — ">=" если правило «X% и более», ">" если «свыше X%».

Если в досье есть ОТДЕЛЬНАЯ таблица обеспечительного покрытия дочерних организаций,
заполни subsidiaries, иначе оставь пустой список.
subsidiary_threshold_percent / subsidiary_unrestricted_below — порог и правило:
дочерняя организация неограниченная, если её доля НИЖЕ порога.

Формат:
{{"ownership":[{{"name":"...","percent":31.2}}],
"ownership_threshold_percent":25.0,"ownership_comparator":">=",
"subsidiaries":[{{"name":"...","percent":11.4}}],
"subsidiary_threshold_percent":50.0,"subsidiary_unrestricted_below":true}}

ДОКУМЕНТ:
{document}"""

ADJUSTMENT_PROMPT = """Прочитай раскрытия аудитора и казначейства для целей проверки
ковенантов. Верни ТОЛЬКО JSON, без пояснений.

ВАЖНО. Часть выводов описывает корректировки, которые аудитор РАССМОТРЕЛ И ОТКЛОНИЛ
(«первоначальная классификация сохраняется», «корректировка не требуется»,
«не производится»). Для них applied = false. Для принятых корректировок applied = true.

reclassifications — переклассификации сумм между статьями.
  from_category / to_category — одно из: {categories}
period_exclusions — операции, исключённые из ковенантного периода (отсечение,
  услуги другого периода, переход рисков в другом периоде).
amount_corrections — операции, сумма которых не отражена в выгрузке реестра;
  amount — фактическая сумма (положительное число), is_expense — расход ли это.
fx_settlements — раскрытия по операциям в валюте, отличной от доллара США.
  Обычно указаны ДВЕ суммы: сумма счёта в иностранной валюте и сумма фактического
  расчёта в долларах США. Перепиши ОБЕ: foreign_amount и foreign_currency — сумма
  и валюта счёта, usd_amount — сумма расчёта в долларах. Не пропускай foreign_amount:
  по этой паре определяется курс.
one_off_items — разовые статьи, рассматриваемые для обратного добавления к EBITDA.
  Перечисли ВСЕ строки таблицы, включая те, что меньше порога существенности:
  отбор по порогу выполняется отдельно, не отбрасывай строки сам.
one_off_materiality_floor — минимальная сумма, начиная с которой статья учитывается.
off_ledger_obligations — обязательства, раскрытые в примечаниях, но не отражённые
  отдельной операцией в леджере. category — одно из перечисленных выше.

Любое поле, которого нет в документе, — пустой список или null. Ничего не додумывай.

Формат:
{{"reclassifications":[{{"txn_id":null,"counterparty":"...","amount":592296.10,
  "from_category":"professional_fees","to_category":"interest_expense","applied":true}}],
"period_exclusions":[{{"txn_id":"TXN-X-0001","reason":"..."}}],
"amount_corrections":[{{"txn_id":"TXN-X-0002","amount":486204.19,"is_expense":true}}],
"fx_settlements":[{{"txn_id":null,"counterparty":"...","foreign_amount":72146.75,
  "foreign_currency":"EUR","usd_amount":83690.23}}],
"one_off_items":[{{"label":"...","counterparty":"...","amount":342905.28}}],
"one_off_materiality_floor":300000.00,
"off_ledger_obligations":[{{"label":"...","amount":918447.52,"category":"payroll"}}]}}

ДОКУМЕНТЫ:
{document}"""

GROUP_PROMPT = """Прочитай консолидированную отчётность материнской компании.
Верни ТОЛЬКО JSON, без пояснений.

В примечаниях встречаются ДВА разных набора данных. Заполни те поля, которые
есть; отсутствующие оставь null. Ничего не додумывай и не считай сам.

(A) Сверка основных средств: остаток на начало года, амортизация за год, остаток
    на конец года, и — если указано — выбытия. Заполни ppe_opening, depreciation,
    ppe_closing, disposals. no_disposals = true, только если в отчётности прямо
    сказано, что выбытий не было.

(B) Отдельные финансовые показатели: заимствования и обязательства по финансовой
    аренде (краткосрочные и долгосрочные), операционная прибыль, амортизация.
    Заполни borrowings_current, borrowings_non_current, finance_leases_current,
    finance_leases_non_current, operating_profit, depreciation_amortisation.

Бери суммы из примечаний (точные доллары), а не из отчётных форм, которые
обычно выражены в тысячах.

Формат:
{{"ppe_opening":null,"ppe_closing":null,"depreciation":null,"disposals":null,
"no_disposals":false,"group_capex_stated":null,
"borrowings_current":null,"borrowings_non_current":null,
"finance_leases_current":null,"finance_leases_non_current":null,
"operating_profit":null,"depreciation_amortisation":null}}

ДОКУМЕНТ:
{document}"""


def _covenant_article(text: str) -> str:
    """The covenant article, plus enough context to read its definitions.

    The article is bounded by the next article heading. Falling back to the
    whole document is safe but wasteful, so it is only used if the heading
    cannot be located.
    """
    flat = text.replace("\xa0", " ")
    match = re.search(r"Стать[яи]\s+(\d+)\s*[—–-]\s*[^\n]{0,40}ковенант", flat, re.IGNORECASE)
    if not match:
        return flat[:12000]
    start = match.start()
    following = re.compile(rf"Стать[яи]\s+{int(match.group(1)) + 1}\s*[—–-]")
    end = following.search(flat, start)
    return flat[start : end.start() if end else start + 12000]


def _covenant_supplement(text: str) -> str:
    """The auditor's covenant supplement, or the whole document if unmarked.

    Everything before the supplement is standard accounting-policy boilerplate
    that mentions exchange rates and related parties in general terms without
    ever giving a figure -- feeding it to the model invites it to answer from
    the boilerplate instead of the disclosures.
    """
    marker = "ДОПОЛНЕНИЕ О СОБЛЮДЕНИИ КОВЕНАНТОВ"
    index = text.find(marker)
    return text[index:] if index != -1 else text


def _strip_page_markers(text: str) -> str:
    return "\n".join(l for l in text.splitlines() if not l.startswith("===== PAGE"))


def _ask(client: KimiClient, prompt: str, max_tokens: int = 6000, attempts: int = 3) -> dict:
    """Ask for one typed JSON object, retrying past an unparseable reply.

    A reply that does not parse is not evidence that the document lacks the
    facts; silently returning ``{}`` once turned a whole EBITDA add-back table
    into "no adjustments found". Retries deliberately bypass the cache so a bad
    reply cannot be replayed.
    """
    for attempt in range(attempts):
        try:
            raw = client.chat(
                [{"role": "user", "content": prompt}], max_tokens, use_cache=attempt == 0
            )
            payload = parse_json(raw)
        except (ValueError, RuntimeError):
            continue
        if isinstance(payload, dict):
            return payload
    return {}


def read_covenants(client: KimiClient, doc: LinkedDoc) -> dict:
    """Parse one borrower's Article 6 into validated per-clause specs."""
    catalogue = "\n".join(f"- {k}: {v}" for k, v in quantity_catalogue().items())
    article = _covenant_article(_strip_page_markers(document_text(doc)))
    payload = _ask(
        client, COVENANT_PROMPT.format(catalogue=catalogue, article=article), max_tokens=8000
    )

    known = set(quantity_catalogue())
    specs: dict[str, dict] = {}
    for spec in payload.get("covenants", []):
        clause = str(spec.get("clause", "")).strip()
        metric = str(spec.get("metric", "")).strip()
        if not clause or not metric:
            continue
        try:
            unknown = names_used(metric) - known
        except FormulaError:
            spec["error"] = f"unparseable metric {metric!r}"
            specs[clause] = spec
            continue
        if unknown:
            spec["error"] = f"metric names unknown quantities: {sorted(unknown)}"
        specs[clause] = spec
    return specs


def read_kyc(client: KimiClient, docs: list[LinkedDoc]) -> dict:
    if not docs:
        return {}
    body = "\n\n".join(_strip_page_markers(document_text(d)) for d in docs)
    return _ask(client, KYC_PROMPT.format(document=body[:14000]), max_tokens=6000)


LIST_FIELDS = (
    "reclassifications",
    "period_exclusions",
    "amount_corrections",
    "fx_settlements",
    "one_off_items",
    "off_ledger_obligations",
)


def read_adjustments(client: KimiClient, docs: list[LinkedDoc]) -> dict:
    """Read every disclosure source for one borrower and merge the findings.

    Each document is read on its own rather than concatenated into one prompt.
    Pooling them made the extraction sensitive to whatever else happened to be
    attached to the borrower: a few thousand characters of unrelated text
    alongside the auditor's supplement was enough for a genuine period exclusion
    to be missed entirely, with valid-looking empty lists returned instead.
    """
    merged: dict = {field: [] for field in LIST_FIELDS}
    merged["one_off_materiality_floor"] = None

    for doc in docs:
        text = document_text(doc)
        body = _covenant_supplement(text) if doc.role == "audit_notes" else text
        payload = _ask(
            client,
            ADJUSTMENT_PROMPT.format(
                categories=", ".join(ALL_CATEGORIES),
                document=f"--- {doc.role} ---\n{_strip_page_markers(body)}"[:16000],
            ),
            max_tokens=8000,
        )
        if not payload:
            continue
        for field in LIST_FIELDS:
            values = payload.get(field)
            if isinstance(values, list):
                merged[field].extend(v for v in values if isinstance(v, dict))
        if merged["one_off_materiality_floor"] is None:
            merged["one_off_materiality_floor"] = payload.get("one_off_materiality_floor")

        _warn_if_transactions_missed(doc, body, payload, merged)

    return merged


def _warn_if_transactions_missed(
    doc: LinkedDoc, body: str, payload: dict, merged: dict
) -> None:
    """Record disclosure documents naming a transaction that nothing picked up.

    A disclosure that names a specific transaction is always saying something
    about it. If none of the extracted findings mentions that id, the read is
    incomplete -- and an incomplete read looks exactly like a clean one, because
    it returns well-formed empty lists.
    """
    cited = set(re.findall(r"TXN-[A-Za-z0-9]+-\d+", body))
    if not cited:
        return
    captured = set(re.findall(r"TXN-[A-Za-z0-9]+-\d+", json.dumps(payload, ensure_ascii=False)))
    for txn_id in sorted(cited - captured):
        merged.setdefault("unresolved_references", []).append(
            {"txn_id": txn_id, "doc_id": doc.doc_id, "role": doc.role}
        )


def read_group_figures(client: KimiClient, docs: list[LinkedDoc]) -> dict:
    if not docs:
        return {}
    body = "\n\n".join(_strip_page_markers(document_text(d)) for d in docs)
    payload = _ask(client, GROUP_PROMPT.format(document=body[:16000]), max_tokens=6000)
    def number(key):
        value = payload.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)

    if number("group_capex_stated") is not None:
        payload["group_capex"] = number("group_capex_stated")
    elif all(number(k) is not None for k in ("ppe_opening", "ppe_closing", "depreciation")):
        # Additions are what is left of the movement once depreciation and any
        # disposals are accounted for. A rollforward that lists no disposals line
        # is treated as having none: requiring an explicit "no disposals""" """
        # sentence discarded otherwise-complete notes that simply do not say it.
        payload["group_capex"] = (
            number("ppe_closing")
            - number("ppe_opening")
            + number("depreciation")
            + (number("disposals") or 0.0)
        )

    debt_parts = [
        number(k)
        for k in (
            "borrowings_current",
            "borrowings_non_current",
            "finance_leases_current",
            "finance_leases_non_current",
        )
    ]
    if any(p is not None for p in debt_parts):
        payload["group_total_debt"] = sum(p for p in debt_parts if p is not None)

    if number("operating_profit") is not None:
        payload["group_ebitda"] = number("operating_profit") + (
            number("depreciation_amortisation") or 0.0
        )
    return payload


def extract_all(client: KimiClient | None = None, workers: int = 6) -> dict:
    """Read every borrower's governing documents into one facts file."""
    client = client or KimiClient()
    manifest = load_manifest()
    scenarios = sorted({d.scenario_id for d in manifest if d.scenario_id})

    def one(scenario_id: str) -> tuple[str, dict]:
        agreements = docs_for(manifest, scenario_id, "loan_agreement")
        adjustment_docs = [
            d
            for d in manifest
            if d.scenario_id == scenario_id
            and not d.superseded
            and d.role in ("audit_notes", "agreed_procedures", "treasury_memo", "borrower_records")
        ]
        facts = {
            "covenants": read_covenants(client, agreements[0]) if agreements else {},
            "kyc": read_kyc(client, docs_for(manifest, scenario_id, "kyc_dossier")),
            "adjustments": read_adjustments(client, adjustment_docs),
            "group": read_group_figures(client, docs_for(manifest, scenario_id, "group_report")),
            "documents": {
                d.role: d.doc_id for d in manifest if d.scenario_id == scenario_id and not d.superseded
            },
        }
        return scenario_id, facts

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = dict(pool.map(one, scenarios))

    write_json(FACTS, results)
    return results
