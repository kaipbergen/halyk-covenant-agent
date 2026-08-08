#!/usr/bin/env python3
"""
Score a submission.json against ground_truth.json using the exact rules
published in CASE.ru.md (Halyk AI Challenge).

Per-cell scoring:
  status           -> 0.50 if exactly "COMPLIANT" or "BREACH" and matches key.
                       If wrong (or missing/malformed): WHOLE CELL = 0.
  actual            -> 0.30 * max(0, 1 - e/0.05),  e = |yours - key| / |key|
                       (linear decay to zero at 5% relative error;
                        key==0 is treated as an absolute-error edge case)
  evidence_txn_id   -> 0.20 if key is not null and yours matches exactly, else 0.
                       If key IS null: these 0.20 points are NOT free — they decay
                       on the SAME scale as `actual`'s error `e` (per the spec:
                       "они убывают вместе с actual по той же шкале"). Any value
                       you send for evidence_txn_id in a null-key cell is ignored.

NOTE: the organizers additionally say cells are "weighted by complexity" when
rolling up to the final leaderboard score. That weighting scheme isn't published,
so this script reports the unweighted per-cell / per-scenario / overall average
(0-1 scale) as a strong, honest proxy for relative quality -- use it to compare
pipeline versions and catch regressions, not to predict the exact leaderboard number.

Usage:
    python score_submission.py submission.json ground_truth.json
"""
import json
import sys


def score_cell(pred: dict | None, key: dict) -> dict:
    result = {"status_pts": 0.0, "actual_pts": 0.0, "evidence_pts": 0.0, "total": 0.0, "notes": []}

    if not isinstance(pred, dict):
        result["notes"].append("cell missing or not an object -> 0")
        return result

    key_status = key.get("status")
    pred_status = pred.get("status")
    if pred_status not in ("COMPLIANT", "BREACH"):
        result["notes"].append(f"status invalid value: {pred_status!r} -> whole cell 0")
        return result
    if pred_status != key_status:
        result["notes"].append(f"status mismatch: got {pred_status}, want {key_status} -> whole cell 0")
        return result
    result["status_pts"] = 0.50

    # --- actual (decaying scale) ---
    key_actual = key.get("actual")
    pred_actual = pred.get("actual")
    e = None
    if isinstance(pred_actual, (int, float)) and not isinstance(pred_actual, bool):
        if key_actual is None:
            e = None
        elif key_actual == 0:
            e = abs(pred_actual - key_actual)  # degenerate case, treat as absolute
        else:
            e = abs(pred_actual - key_actual) / abs(key_actual)
    else:
        result["notes"].append("actual missing or not numeric -> 0 actual pts (and evidence decays too if key evidence is null)")

    if e is not None:
        frac = max(0.0, 1.0 - e / 0.05)
        result["actual_pts"] = round(0.30 * frac, 6)
        if frac < 1.0:
            result["notes"].append(f"actual off by {e*100:.2f}% -> {result['actual_pts']:.3f}/0.30")
    else:
        frac = 0.0  # used below for null-evidence decay too

    # --- evidence_txn_id ---
    key_evidence = key.get("evidence_txn_id")
    pred_evidence = pred.get("evidence_txn_id")
    if key_evidence is not None:
        if pred_evidence == key_evidence:
            result["evidence_pts"] = 0.20
        else:
            result["notes"].append(f"evidence_txn_id mismatch: got {pred_evidence!r}, want {key_evidence!r} -> 0/0.20")
    else:
        # decays on the same scale as actual's error
        result["evidence_pts"] = round(0.20 * frac, 6)
        if frac < 1.0:
            result["notes"].append(f"key evidence is null -> these 0.20 ride actual's accuracy: {result['evidence_pts']:.3f}/0.20")

    result["total"] = round(result["status_pts"] + result["actual_pts"] + result["evidence_pts"], 6)
    return result


def main():
    if len(sys.argv) != 3:
        print(__doc__)
        sys.exit(1)

    sub_path, key_path = sys.argv[1], sys.argv[2]
    submission = json.load(open(sub_path, encoding="utf-8"))
    ground_truth = json.load(open(key_path, encoding="utf-8"))

    answers = submission.get("answers", {})
    scenarios = ground_truth.get("scenarios", {})

    grand_total = 0.0
    grand_max = 0.0
    scenario_rows = []

    for sid, sdata in scenarios.items():
        covenants = sdata.get("covenants", {})
        s_total = 0.0
        s_max = 0.0
        cell_rows = []
        for cid, key_cell in covenants.items():
            pred_cell = answers.get(sid, {}).get(cid)
            r = score_cell(pred_cell, key_cell)
            s_total += r["total"]
            s_max += 1.0
            cell_rows.append((cid, r))
        grand_total += s_total
        grand_max += s_max
        scenario_rows.append((sid, s_total, s_max, cell_rows))

    scenario_rows.sort(key=lambda r: r[0])

    print("=" * 72)
    print(f"{'Scenario':<10}{'Cell':<8}{'status':>8}{'actual':>9}{'evid':>8}{'total':>9}  notes")
    print("=" * 72)
    for sid, s_total, s_max, cell_rows in scenario_rows:
        for cid, r in cell_rows:
            notes = "; ".join(r["notes"])
            print(f"{sid:<10}{cid:<8}{r['status_pts']:>8.2f}{r['actual_pts']:>9.3f}"
                  f"{r['evidence_pts']:>8.3f}{r['total']:>9.3f}  {notes}")
        print(f"{'':<10}{'subtotal':<8}{'':>8}{'':>9}{'':>8}{s_total:>9.3f} / {s_max:.1f}")
        print("-" * 72)

    pct = 100.0 * grand_total / grand_max if grand_max else 0.0
    print(f"\nOVERALL (unweighted): {grand_total:.3f} / {grand_max:.1f}  ({pct:.1f}%)")
    print("Note: final leaderboard score applies an undisclosed per-cell complexity")
    print("weighting on top of this -- treat this number as a relative quality signal,")
    print("not the literal contest score.")


if __name__ == "__main__":
    main()
