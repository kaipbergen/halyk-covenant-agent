"""The vocabulary shared by covenant parsing, ledger classification and compute.

One list, three consumers: the model is told these category names when it sorts
transactions, told these quantity names when it writes down a covenant's
formula, and the compute stage produces exactly these quantities. Keeping them
in one place is what stops a covenant referring to something no one computes.

Two conventions matter and are relied on throughout:

*Categories are narrow.* "Operating expenses" means the cost of running the
business's own operations, not "any expense" -- EBITDA is revenue minus that
narrow line, and widening it silently destroys every EBITDA-based covenant.

*Sign carries meaning.* Expenses are booked negative and refunds, credits,
rebates and returns of an expense are booked positive. An expense quantity
therefore sums only the negative rows of its category, which excludes reversals
without anyone having to judge whether a description is a reversal.
"""

from __future__ import annotations

# category -> the natural direction of money for that category
EXPENSE_CATEGORIES = {
    "operating_expenses": "Прямые расходы на эксплуатацию и обслуживание собственных "
    "производственных активов (servicing / operating / maintenance costs). "
    "НЕ включает маркетинг, страхование, связь, аренду, налоги, проценты, персонал.",
    "capital_expenditure": "Приобретение основных средств и оборудования.",
    "lease_rent": "Аренда и лизинговые платежи за землю, помещения, оборудование.",
    "payroll": "Оплата труда персонала и связанные выплаты.",
    "utilities": "Электроэнергия, вода, тепло, газ, стоки и аналогичные коммунальные поставки.",
    "taxes": "Налоги, сборы, пошлины и обязательные платежи.",
    "interest_expense": "Проценты и вознаграждение по займам и кредитным линиям.",
    "insurance_premiums": "Страховые премии и взносы.",
    "marketing": "Маркетинг, реклама, спонсорство, выставки, медиазакупки.",
    "telecom_it": "Услуги связи и ИТ.",
    "professional_fees": "Консультационные, юридические и управленческие услуги.",
    "asset_transfer_to_subsidiary": "Передача капитальных активов дочерней организации.",
}

INFLOW_CATEGORIES = {
    "revenue": "Выручка от основной деятельности — поступления от продажи товаров, "
    "услуг, мощности («sales settlement»). НЕ включает возвраты, скидки, "
    "компенсации, возмещения, депозиты и налоговые возвраты.",
    "financing_inflow": "Поступления по финансированию — выборка займа, кредитной линии.",
}

OTHER_CATEGORY = "other"

ALL_CATEGORIES = [*EXPENSE_CATEGORIES, *INFLOW_CATEGORIES, OTHER_CATEGORY]

# Quantity name -> the category (if any) it aggregates.
EXPENSE_QUANTITIES = {
    "OPERATING_EXPENSES": "operating_expenses",
    "CAPEX": "capital_expenditure",
    "LEASE_RENT": "lease_rent",
    "PAYROLL": "payroll",
    "UTILITIES": "utilities",
    "TAXES": "taxes",
    "INTEREST_EXPENSE": "interest_expense",
    "INSURANCE_PREMIUMS": "insurance_premiums",
    "MARKETING": "marketing",
    "TELECOM_IT": "telecom_it",
    "PROFESSIONAL_FEES": "professional_fees",
    "ASSET_TRANSFERS_TO_SUBSIDIARIES": "asset_transfer_to_subsidiary",
}

INFLOW_QUANTITIES = {"REVENUE": "revenue", "FINANCING_INFLOWS": "financing_inflow"}

# Quantities that are not a plain category total.
DERIVED_QUANTITIES = {
    "EBITDA": "Выручка минус Операционные расходы (REVENUE - OPERATING_EXPENSES).",
    "ADJUSTED_EBITDA": "EBITDA плюс разовые статьи, признанные аудитором подлежащими "
    "обратному добавлению и прошедшие порог существенности.",
    "EBITDA_ADDBACKS": "Сумма только тех разовых статей, которые проходят порог существенности.",
    "RELATED_PARTY_PAYMENTS": "Платежи контрагентам, признанным связанными сторонами по "
    "досье KYC, независимо от категории расхода.",
    "ASSET_TRANSFERS_TO_UNRESTRICTED_SUBSIDIARIES": "Передачи капитальных активов только "
    "тем дочерним организациям, которые признаны неограниченными.",
    "TOTAL_DEBT": "Совокупный долг САМОГО ЗАЁМЩИКА (все процентные заимствования и "
    "обязательства по финансовой аренде). Это балансовый показатель: он берётся из "
    "раскрытий и отсутствует, если ни один документ заёмщика его не приводит.",
    "GROUP_CAPEX": "Капитальные затраты Группы по консолидированной отчётности материнской "
    "компании.",
    "GROUP_TOTAL_DEBT": "Совокупный долг ГРУППЫ по консолидированной отчётности материнской "
    "компании. Использовать ТОЛЬКО если в тексте ковенанта прямо сказано «Группы» или "
    "«консолидированный». Для долга самого Заёмщика НЕ подходит.",
    "GROUP_EBITDA": "EBITDA ГРУППЫ по консолидированной отчётности материнской компании. "
    "Использовать ТОЛЬКО для консолидированных показателей Группы, не для Заёмщика.",
    "REVENUE_Q1": "Выручка, признанная в первом квартале периода.",
    "REVENUE_Q2": "Выручка, признанная во втором квартале периода.",
    "REVENUE_Q3": "Выручка, признанная в третьем квартале периода.",
    "REVENUE_Q4": "Выручка, признанная в четвёртом квартале периода.",
}

# Obligations disclosed in the notes but never booked as a transaction. Exposed
# per category so a covenant can pull in exactly the one its wording names.
DISCLOSED_PREFIX = "DISCLOSED_"


def disclosed_quantity(category: str) -> str:
    return f"{DISCLOSED_PREFIX}{category.upper()}"


def quantity_catalogue() -> dict[str, str]:
    """Every quantity a covenant formula may reference, with a description."""
    out: dict[str, str] = {}
    for name, category in EXPENSE_QUANTITIES.items():
        out[name] = EXPENSE_CATEGORIES[category]
    for name, category in INFLOW_QUANTITIES.items():
        out[name] = INFLOW_CATEGORIES[category]
    out.update(DERIVED_QUANTITIES)
    for category in EXPENSE_CATEGORIES:
        out[disclosed_quantity(category)] = (
            f"Раскрытые в примечаниях, но не проведённые в леджере обязательства "
            f"категории «{category}»."
        )
    return out


# Quantities that come from a document rather than from the ledger. A ledger
# category with no transactions is genuinely zero; a group figure with no group
# report is *unknown*, and silently treating it as zero produces a confident
# wrong answer instead of an admission. These are therefore left absent from the
# values map when unavailable, so any formula referencing one fails loudly and
# the cell is flagged rather than quietly computed against nothing.
DOCUMENT_SOURCED_QUANTITIES = frozenset(
    {"TOTAL_DEBT", "GROUP_CAPEX", "GROUP_TOTAL_DEBT", "GROUP_EBITDA"}
)
