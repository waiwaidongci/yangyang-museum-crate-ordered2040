"""Explore the C42 deterministic batch and the approved ordered-logistic model.

Read-only exploration: uses the project's own fixture + algorithm code.
Run with the prepared venv python in isolated mode.
"""
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, "/workspace/backend")

import numpy as np
from sklearn.model_selection import StratifiedKFold

from src.domain.fixture import sample_rows
from src.domain.contract import Parameters, RULE
from src.domain import algorithm

rows = sample_rows()
print("total rows:", len(rows))
print("depots:", Counter(r["depot"] for r in rows))
print("channels:", Counter(r["foam_channel"] for r in rows))
print("observed flag:", Counter(r["observed"] for r in rows))

hist = [r for r in rows if r["observed"]]
waiting = [r for r in rows if not r["observed"]]
print("history:", len(hist), "waiting:", len(waiting))
print("validated tier counts (history):", Counter(r["validated_tier"] for r in hist))
print("tier x depot:", {d: Counter(r["validated_tier"] for r in hist if r["depot"] == d)
                      for d in sorted({r["depot"] for r in hist})})
print("tier x channel:", {c: Counter(r["validated_tier"] for r in hist if r["foam_channel"] == c)
                          for c in sorted({r["foam_channel"] for r in hist})})
print("depot x channel cells (history):")
cells = Counter((r["depot"], r["foam_channel"]) for r in hist)
for d in sorted({r["depot"] for r in hist}):
    print("  ", d, {c: cells[(d, c)] for c in sorted({r["foam_channel"] for r in hist})})

# Official evaluation path (same as POST /api/runs with default parameters).
res = algorithm.evaluate(rows, Parameters())
print("\n== official evaluate (all 180; candidates = waiting 30) ==")
print("metrics:", res["metrics"])
handoff_eligible = res["metrics"][RULE["metric"]] <= RULE["threshold"]
print("rule:", RULE["metric"], "<=", RULE["threshold"], "-> eligible/approved:", handoff_eligible)
print("diagnostics:", res["diagnostics"])
recs = res["records"]
print("candidate records:", len(recs), "review flags:", Counter(r["review"] for r in recs))
print("model recommended mm for waiting:", Counter(r["recommended_liner_mm"] for r in recs))
for r in recs:
    if r["review"]:
        print("  review:", r["id"], r["depot"], r["foam_channel"], r["recommended_liner_mm"],
              "conf", round(r["tier_confidence"], 3), "probs",
              round(r["thin_probability"], 3), round(r["standard_probability"], 3),
              round(r["thick_probability"], 3))

# Official holdout split predictions (the approval model's out-of-sample test).
ordered = sorted(hist, key=lambda r: r["id"])
labels = np.asarray([r["validated_tier"] for r in ordered])
train, test = __import__("sklearn.model_selection", fromlist=["train_test_split"]).train_test_split(
    ordered, test_size=.28, random_state=algorithm.SEED, stratify=labels)
fit_model = algorithm.fit(train)
hold = algorithm.score(fit_model, test)
actual = np.asarray([r["validated_tier"] for r in test])
pred = hold.argmax(axis=1) + 1
print("\n== official holdout (n=%d) ==" % len(test))
print("holdout accuracy:", float((pred == actual).mean()), "confusion rows actual1-3 x pred1-3:")
for a in (1, 2, 3):
    print("  actual", a, [int(((actual == a) & (pred == p)).sum()) for p in (1, 2, 3)])
print("holdout mismatches:")
for r, p, pr in zip(test, pred, hold):
    if p != r["validated_tier"]:
        print("  ", r["id"], r["depot"], r["foam_channel"], "true", r["validated_tier"],
              algorithm.THICKNESSES[r["validated_tier"]], "pred", p,
              algorithm.THICKNESSES[int(p)], "probs", np.round(pr, 3))

# Stratified 5-fold OOF predictions for ALL history boxes with the same fitter.
skf = StratifiedKFold(n_splits=5, shuffle=True, random_state=71)
oof_pred = np.zeros(len(ordered), dtype=int)
oof_prob = np.zeros((len(ordered), 3))
for tr_idx, te_idx in skf.split(ordered, labels):
    m = algorithm.fit([ordered[i] for i in tr_idx])
    p = algorithm.score(m, [ordered[i] for i in te_idx])
    oof_prob[te_idx] = p
    oof_pred[te_idx] = p.argmax(axis=1) + 1
print("\n== 5-fold OOF over 150 calibrated boxes ==")
print("OOF accuracy:", float((oof_pred == labels).mean()))
for a in (1, 2, 3):
    print("  actual", a, [int(((labels == a) & (oof_pred == p)).sum()) for p in (1, 2, 3)])
print("OOF recommended mm counts:", Counter(algorithm.THICKNESSES[int(p)] for p in oof_pred))

# Baseline A: global uniform 20mm (the most common legacy "one thickness" choice).
for name, rule in [
    ("global-modal-20", lambda r: 2),
    ("station-modal", None),
]:
    if name == "station-modal":
        chan_tier = {c: Counter(r["validated_tier"] for r in ordered if r["foam_channel"] == c).most_common(1)[0][0]
                     for c in sorted({r["foam_channel"] for r in ordered})}
        print("station modal tiers:", chan_tier)
        base_pred = np.array([chan_tier[r["foam_channel"]] for r in ordered])
    else:
        base_pred = np.full(len(ordered), 2, dtype=int)
    mism = base_pred != labels
    print(name, "accuracy:", float((~mism).mean()), "mismatches:", int(mism.sum()))
    by_dep = defaultdict(lambda: [0, 0])
    by_chan = defaultdict(lambda: [0, 0])
    for r, y, p in zip(ordered, labels, base_pred):
        by_dep[r["depot"]][1] += 1
        by_dep[r["depot"]][0] += int(p != y)
        by_chan[r["foam_channel"]][1] += 1
        by_chan[r["foam_channel"]][0] += int(p != y)
    print("  by depot mismatch/n:", dict(by_dep))
    print("  by channel mismatch/n:", dict(by_chan))

# OOF mismatch by depot / channel
print("OOF by depot:")
for d in sorted({r["depot"] for r in ordered}):
    idx = [i for i, r in enumerate(ordered) if r["depot"] == d]
    mm = int((oof_pred[idx] != labels[idx]).sum())
    print("  ", d, "mismatch", mm, "/", len(idx))
print("OOF by channel:")
for c in sorted({r["foam_channel"] for r in ordered}):
    idx = [i for i, r in enumerate(ordered) if r["foam_channel"] == c]
    mm = int((oof_pred[idx] != labels[idx]).sum())
    print("  ", c, "mismatch", mm, "/", len(idx))

# Save OOF table for the trial builder.
out = Path("/workspace/pad_trial/out/explore_oof.json")
out.write_text(__import__("json").dumps({
    "oof": [{"id": r["id"], "depot": r["depot"], "station": r["foam_channel"],
             "truth_tier": int(y), "truth_mm": algorithm.THICKNESSES[int(y)],
             "model_tier": int(p), "model_mm": algorithm.THICKNESSES[int(p)],
             "model_probs": [round(float(x), 6) for x in pr],
             "pickup_hours": r["pickup_hours"],
             "gap_mm": r["gap_mm"], "deflection_mm": r["deflection_mm"],
             "vibration_mm": r["vibration_mm"], "fixture_load_kg": r["fixture_load_kg"]}
            for r, y, p, pr in zip(ordered, labels, oof_pred, oof_prob)],
    "official_metrics": res["metrics"],
    "eligible": bool(handoff_eligible),
}, ensure_ascii=False, indent=2), encoding="utf-8")
print("\nwrote", out)
