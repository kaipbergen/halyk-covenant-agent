# Трасса рассуждений — как агент пришёл к ответам

Отобранная выдержка из `build/trace.json`, формируемая скриптом
`scripts/make_trace_doc.py`. Полная трасса охватывает все 36 ячеек; ниже
выбраны такие, которые покрывают каждую отдельную форму ковенанта и каждый
механизм набора данных, на котором наивный конвейер ошибается.

По каждой ячейке конвейер фиксирует формулу, в которую разобран пункт,
формулировку договора, из которой она получена, величины, вошедшие в расчёт,
раскрытые корректировки, применённые к реестру до расчёта, и результат
контрфактической проверки, определивший `evidence_txn_id`.

> Заголовки разделов и подписи полей ниже выводятся конвейером и остаются на
> английском языке, как и весь код: это дословный вывод программы, а не
> пояснительный текст. Файл генерируется автоматически, поэтому при следующем
> запуске `scripts/make_trace_doc.py` вводная часть выше вернётся к английской
> версии из генератора.

## B1 — clause 6.1
*Коэффициент, исход которого определяет переклассификация аудитора*

```
metric     EBITDA / INTEREST_EXPENSE
direction  min   threshold  2.0
result     1.6761 vs min 2.00
```

> Коэффициент покрытия процентов означает отношение показателя EBITDA (Выручка за вычетом Операционных расходов) к Процентным расходам за период

| quantity | value |
|---|---:|
| `EBITDA` | 3,575,342.12 |
| `INTEREST_EXPENSE` | 2,133,129.39 |

**Adjustments applied before computing:**
- TXN-B1-0020: reclassified to interest_expense
- Irtysh Advisory Bureau: not applied - mentioned without a stated conclusion

**Related parties (from the KYC ownership table and its threshold):** `ertis capital llp`

**Evidence:** removing the reclassification on TXN-B1-0020 flips the verdict to COMPLIANT

---

## P3 — clause 6.1
*Условный (springing) ковенант + пересчёт иностранной валюты*

```
metric     FINANCING_INFLOWS / EBITDA
direction  max   threshold  1.7
result     1.7136 vs max 1.70
```

> Ограничение отношения поступлений по финансированию к EBITDA величиной 1.70x за период с 2025-01-01 по 2025-12-31

| quantity | value |
|---|---:|
| `EBITDA` | 3,175,820.12 |
| `FINANCING_INFLOWS` | 5,442,118.93 |

**Adjustments applied before computing:**
- TXN-P3-0024: EUR->USD 710,945.73 (rate 1.160000 implied by $83,690.23 / 72,146.75 EUR)

**Related parties (from the KYC ownership table and its threshold):** `turan capital llp`

**Evidence:** TXN-P3-0024 alone determines the verdict; without it it flips

---

## P4 — clause 6.1
*Скорректированная EBITDA: обратные добавления, отфильтрованные по существенности и по категории*

```
metric     ADJUSTED_EBITDA / REVENUE
direction  min   threshold  0.28
result     0.3314 vs min 0.28
```

> Скорректированная EBITDA рассчитывается как Выручка за вычетом Операционных расходов с прибавлением разовых статей, признанных аудиторами Заёмщика подлежащими обратному добавлению согласно раскрытой учётной политике

| quantity | value |
|---|---:|
| `ADJUSTED_EBITDA` | 2,321,317.34 |
| `REVENUE` | 7,004,318.47 |

**Related parties (from the KYC ownership table and its threshold):** `aral capital partners llp`

**Evidence:** no single transaction changes the verdict - aggregate test

---

## P5 — clause 6.1
*Показатель уровня Группы, выведенный из сверки движения основных средств материнской компании*

```
metric     GROUP_CAPEX / EBITDA
direction  max   threshold  9.0
result     9.4487 vs max 9.00
```

> Капитальные затраты Группы определяются по консолидированной отчётности конечной материнской компании Группы и включают затраты всех участников Группы; EBITDA Заёмщика рассчитывается по его собственной отчётности как Выручка за вычетом Операционных расходов

| quantity | value |
|---|---:|
| `EBITDA` | 2,312,216.15 |
| `GROUP_CAPEX` | 21,847,362.55 |

**Related parties (from the KYC ownership table and its threshold):** `sarybel capital llp`

**Evidence:** no single transaction changes the verdict - aggregate test

---

## P9 — clause 6.1
*Коэффициент, опирающийся на статус дочерней организации из досье KYC*

```
metric     ASSET_TRANSFERS_TO_UNRESTRICTED_SUBSIDIARIES / CAPEX
direction  max   threshold  0.15
result     0.2173 vs max 0.15
```

> совокупная стоимость капитальных активов, переданных Неограниченным дочерним организациям за период с 2025-01-01 по 2025-12-31, превышала 0.15x совокупных капитальных затрат Заёмщика

| quantity | value |
|---|---:|
| `ASSET_TRANSFERS_TO_UNRESTRICTED_SUBSIDIARIES` | 418,204.37 |
| `CAPEX` | 1,924,986.29 |

**Related parties (from the KYC ownership table and its threshold):** `ulytau capital llp`

**Evidence:** TXN-P9-0025 alone determines the verdict; without it it flips

---

## P8 — clause 6.1
*Пустая сумма в выгрузке реестра + обязательство, не проведённое в учёте*

```
metric     PAYROLL + DISCLOSED_PAYROLL
direction  max   threshold  4000000
result     4,221,314.9500 vs max 4,000,000.00
```

> Совокупные обязательства по персоналу означают сумму (а) всех расходов на оплату труда, понесённых Заёмщиком, и (б) совокупного обязательства Заёмщика по любой программе выходных пособий, сокращения или удержания персонала

| quantity | value |
|---|---:|
| `DISCLOSED_PAYROLL` | 918,447.52 |
| `PAYROLL` | 3,302,867.43 |

**Adjustments applied before computing:**
- TXN-P8-0031: amount supplied from disclosure (-884,204.16)

**Related parties (from the KYC ownership table and its threshold):** `syrdarya capital holding llp`

**Evidence:** removing the amount_correction on TXN-P8-0031 flips the verdict to COMPLIANT

---

## P10 — clause 6.1
*Одна переклассификация принята, другая прямо отклонена*

```
metric     INSURANCE_PREMIUMS / (LEASE_RENT + UTILITIES)
direction  min   threshold  0.2
result     0.2408 vs min 0.20
```

> отношение Страховых премий к сумме Арендных и Коммунальных расходов составляло не менее 0.20x

| quantity | value |
|---|---:|
| `INSURANCE_PREMIUMS` | 390,781.83 |
| `LEASE_RENT` | 1,204,663.28 |
| `UTILITIES` | 418,204.37 |

**Adjustments applied before computing:**
- TXN-P10-0017: reclassified to insurance_premiums
- TXN-P10-0012: not applied - reclassification to insurance_premiums was considered and declined

**Related parties (from the KYC ownership table and its threshold):** `saryarka capital partners llp`

**Evidence:** removing the reclassification on TXN-P10-0017 flips the verdict to BREACH

---

## B4 — clause 6.1
*Отсечение периода, выводящее выручку за пределы ковенантного периода*

```
metric     REVENUE_Q4
direction  min   threshold  3500000
result     3,084,375.6800 vs min 3,500,000.00
```

> Выручка за четвёртый квартал включает только Выручку, признанную в этом квартале, определяемую на основании аудированной отчётности Заёмщика

| quantity | value |
|---|---:|
| `REVENUE_Q4` | 3,084,375.68 |

**Adjustments applied before computing:**
- TXN-B4-0026: excluded from the covenant period

**Related parties (from the KYC ownership table and its threshold):** `kazyna capital llp`, `shymkent fuel distributors llp`

**Evidence:** removing the period_exclusion on TXN-B4-0026 flips the verdict to COMPLIANT

---

## B1 — clause 6.2
*Наибольшая из двух названных статей накладных расходов, а не их сумма*

```
metric     max(PAYROLL, UTILITIES)
direction  max   threshold  1500000
result     1,284,663.4200 vs max 1,500,000.00
```

> отдельными статьями накладных расходов признаются, по отдельности, а не в совокупности: (а) расходы на оплату труда и (б) расходы на коммунальные услуги

| quantity | value |
|---|---:|
| `PAYROLL` | 1,284,663.42 |
| `UTILITIES` | 937,215.88 |

**Adjustments applied before computing:**
- TXN-B1-0020: reclassified to interest_expense
- Irtysh Advisory Bureau: not applied - mentioned without a stated conclusion

**Related parties (from the KYC ownership table and its threshold):** `ertis capital llp`

**Evidence:** no single transaction changes the verdict - aggregate test

---

## P1 — clause 6.3
*Связанная сторона по порогу владения, а не по назначению платежа*

```
metric     RELATED_PARTY_PAYMENTS
direction  max   threshold  450000
result     283,664.1800 vs max 450,000.00
```

> не допускать, чтобы совокупный объём платежей в пользу связанных сторон за период с 2025-01-01 по 2025-12-31 превышал $450,000.00

| quantity | value |
|---|---:|
| `RELATED_PARTY_PAYMENTS` | 283,664.18 |

**Adjustments applied before computing:**
- TXN-P1-0045: excluded from the covenant period

**Related parties (from the KYC ownership table and its threshold):** `aktau holdings llp`

**Evidence:** no single transaction changes the verdict - aggregate test

---

## Отмечено для проверки

Транзакции, названные в раскрывающем документе, которые не покрыты ни одним
извлечённым выводом. Неполное извлечение внешне неотличимо от полного, поэтому
такие случаи выносятся наружу, а не считаются безобидными по умолчанию.

- `P10` TXN-P10-0021 — cited in audit_notes `4db1d630055f`
