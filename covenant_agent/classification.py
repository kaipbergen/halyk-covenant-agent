"""Stage 4 — sort every in-scope transaction into a covenant category.

The ledger has no category column, and the counterparty name is noise: a tax
payment is booked against "Ironwood Insurance LLC" and an insurance premium
against "Bridgeport Tax Advisory Services". Only the description carries the
signal, so that is what is classified, with the counterparty passed along solely
because it matters later for related-party matching.

Transactions are classified in small batches of short typed JSON. Batching keeps
the number of calls sane; keeping each answer to ``{"txn_id": category}`` pairs
keeps it in the output shape that is reproducible on this endpoint.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from .config import LEDGER_CLASSIFICATION
from .jsonio import parse_json, write_json
from .ledger import Transaction, load_ledger
from .llm import KimiClient
from .metrics import ALL_CATEGORIES, EXPENSE_CATEGORIES, INFLOW_CATEGORIES, OTHER_CATEGORY

BATCH_SIZE = 20

CLASSIFY_PROMPT = """Отнеси каждую операцию к одной категории по её описанию.
Верни ТОЛЬКО JSON, без пояснений.

КАТЕГОРИИ:
{categories}
- other: всё остальное, в том числе любые возвраты, скидки, компенсации, возмещения,
  рибейты, освобождение депозитов и корректировочные кредиты.

ПРАВИЛА:
1. Категорию определяет ОПИСАНИЕ операции, а НЕ название контрагента. Название
   контрагента в этом наборе данных не связано с характером платежа.
2. "revenue" — только поступления от продажи товаров, услуг или мощности
   («sales settlement»). Возвраты налогов, возвраты депозитов, возвраты переплат,
   рибейты и любые компенсации — это НЕ выручка.
3. "operating_expenses" — только прямые расходы на эксплуатацию, обслуживание и
   ремонт собственных производственных объектов. Маркетинг, страхование, связь,
   аренда, налоги, проценты и оплата труда имеют свои отдельные категории и в
   operating_expenses НЕ входят.

Формат: {{"classifications":[{{"txn_id":"TXN-X-0001","category":"taxes"}}]}}

ОПЕРАЦИИ:
{transactions}"""


def _category_menu() -> str:
    lines = [f"- {name}: {desc}" for name, desc in INFLOW_CATEGORIES.items()]
    lines += [f"- {name}: {desc}" for name, desc in EXPENSE_CATEGORIES.items()]
    return "\n".join(lines)


def _render(transactions: list[Transaction]) -> str:
    rows = []
    for t in transactions:
        direction = "поступление" if (t.amount or 0) > 0 else "расход"
        rows.append(f"{t.txn_id} | {direction} | {t.counterparty} | {t.description}")
    return "\n".join(rows)


def _classify_batch(client: KimiClient, batch: list[Transaction]) -> dict[str, str]:
    prompt = CLASSIFY_PROMPT.format(
        categories=_category_menu(), transactions=_render(batch)
    )
    expected = {t.txn_id for t in batch}
    out: dict[str, str] = {}

    for attempt in range(3):
        try:
            payload = parse_json(
                client.chat(
                    [{"role": "user", "content": prompt}], 8000, use_cache=attempt == 0
                )
            )
        except (ValueError, RuntimeError):
            continue
        for row in (payload or {}).get("classifications", []):
            txn_id, category = row.get("txn_id"), row.get("category")
            if txn_id in expected and category in ALL_CATEGORIES:
                out[txn_id] = category
        if expected <= out.keys():
            break

    # A transaction the model never returned is left uncategorised rather than
    # guessed; "other" contributes to no covenant quantity, so an omission shows
    # up as a shortfall in the trace instead of as a wrong number.
    for txn_id in expected - out.keys():
        out[txn_id] = OTHER_CATEGORY
    return out


def classify_ledger(
    scenario_ids: list[str], client: KimiClient | None = None, workers: int = 8
) -> dict[str, str]:
    """Return ``txn_id -> category`` for every transaction of the given scenarios."""
    client = client or KimiClient()
    wanted = set(scenario_ids)
    transactions = [t for t in load_ledger() if t.scenario_id in wanted]
    batches = [
        transactions[i : i + BATCH_SIZE] for i in range(0, len(transactions), BATCH_SIZE)
    ]

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = pool.map(lambda b: _classify_batch(client, b), batches)

    categories: dict[str, str] = {}
    for chunk in results:
        categories.update(chunk)

    write_json(LEDGER_CLASSIFICATION, categories)
    return categories
