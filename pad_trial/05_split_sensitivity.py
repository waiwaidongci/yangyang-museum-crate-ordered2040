"""Split-seed sensitivity: does the conclusion depend on the realized random split?

For 1000 within-depot 25/25 splits (different seeds), recompute the plan-level
mismatch counts for the model arm (OOF recommendations) and the original arm
(locked per-station legacy thickness). Inventory substitutions and receipt
noise are layered on top in the actual locked trial and only widen the bounds
reported by 03_analyze; this check isolates randomization luck.
"""
import json
from collections import Counter
from pathlib import Path

import numpy as np

OUT = Path("/workspace/pad_trial/out")
oof = json.loads((OUT / "explore_oof.json").read_text(encoding="utf-8"))["oof"]
STATIONS = ["base", "corner", "left-rail", "right-rail"]
votes = {s: Counter() for s in STATIONS}
for r in oof:
    votes[r["station"]][r["truth_tier"]] += 1
legacy_tier = {s: min(t for t, c in v.items() if c == max(v.values())) for s, v in votes.items()}

by_depot = {}
for d in ("main-store", "river-gallery", "west-arts"):
    by_depot[d] = sorted((r for r in oof if r["depot"] == d), key=lambda r: r["id"])

def split_counts(seed):
    rng = np.random.default_rng(seed)
    m_err = o_err = 0
    for d, group in by_depot.items():
        perm = rng.permutation(len(group))
        m_idx = set(perm[:25].tolist())
        for j, r in enumerate(group):
            if j in m_idx:
                m_err += int(r["model_tier"] != r["truth_tier"])
            else:
                o_err += int(legacy_tier[r["station"]] != r["truth_tier"])
    return m_err, o_err


diffs, m_errs, o_errs = [], [], []
for seed in range(1000):
    m_err, o_err = split_counts(seed)
    m_errs.append(m_err)
    o_errs.append(o_err)
    diffs.append(o_err - m_err)

realized_m, realized_o = split_counts(20261204)
res = {
    "splits": 1000,
    "model_plan_mismatch_boxes": {"min": min(m_errs), "p5": int(np.percentile(m_errs, 5)),
                                  "median": int(np.median(m_errs)), "p95": int(np.percentile(m_errs, 95)),
                                  "max": max(m_errs)},
    "original_plan_mismatch_boxes": {"min": min(o_errs), "p5": int(np.percentile(o_errs, 5)),
                                     "median": int(np.median(o_errs)), "p95": int(np.percentile(o_errs, 95)),
                                     "max": max(o_errs)},
    "original_minus_model_mismatch": {"min": min(diffs), "median": int(np.median(diffs)), "max": max(diffs)},
    "splits_where_model_worse_or_equal": sum(1 for x in diffs if x <= 0),
    "realized_trial_split_seed_20261204": {
        "model_plan_mismatch": realized_m,
        "original_plan_mismatch": realized_o,
        "ledger_itt_rework_after_issuance_cleaning": {"model": 17, "original": 45},
        "note": "M arm had no substitutions so its ITT rework equals plan mismatch; "
                "O arm plan mismatches 46, substitutions net -1 (two 12->32 borrows matched "
                "truth 32 and removed rework; one correct 20 box was switched to 32 and added one).",
    },
}
(OUT / "split_sensitivity.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(res, ensure_ascii=False, indent=2))
