"""Independent verification of the trial accounting from raw ledger CSVs.

Does not import 03_analyze; re-derives every gate input with plain stdlib.
Exits non-zero if any protocol invariant or the final gate is violated.
"""
import csv
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

LED = Path("/workspace/pad_trial/out/ledger")
OUT = Path("/workspace/pad_trial/out")
CUTOFF = datetime(2026, 12, 4, 18, 0)
ok = True


def check(name, cond, detail=""):
    global ok
    print(f"[{'PASS' if cond else 'FAIL'}] {name} {detail}")
    if not cond:
        ok = False


def rows(name):
    with (LED / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


# manifest checksums
man = json.loads((LED / "ledger_manifest.json").read_text(encoding="utf-8"))
for fname, digest in man["files"].items():
    check(f"checksum {fname}", sha(LED / fname) == digest)

assign = rows("locked_assignment.csv")
evraw = rows("assembly_events.csv")
rcpts = rows("receipts.csv")
iss = rows("pad_issuances.csv")

arm = {r["box_id"]: r["original_arm"] for r in assign}
depot = {r["box_id"]: r["depot"] for r in assign}
station = {r["box_id"]: r["station"] for r in assign}
check("population 150", len(assign) == 150)
check("each depot 25/25",
      Counter((r["depot"], r["original_arm"]) for r in assign) ==
      Counter({(d, g): 25 for d in ("main-store", "river-gallery", "west-arts")
               for g in ("model", "original")}))
cov = Counter((r["station"], r["original_arm"]) for r in assign)
check("every station has both arms",
      all(cov[(s, g)] > 0 for s in ("base", "corner", "left-rail", "right-rail")
          for g in ("model", "original")), str(dict(cov)))

# dedup by event_id keeping first raw_row_id
seen, ev = set(), []
dup = 0
for e in sorted(evraw, key=lambda x: x["raw_row_id"]):
    if e["event_id"] in seen:
        dup += 1
        continue
    seen.add(e["event_id"])
    ev.append(e)
check("exactly 6 duplicate rows removed", dup == 6, f"dup={dup}")
check("deduped events 216", len(ev) == 216)

# late retained + attribution by record shift/box
late = [e for e in ev if datetime.fromisoformat(e["arrived_at"]) > CUTOFF]
check("13 late events retained", len(late) == 13, f"late={len(late)}")
check("all events carry original shift", all(e["shift_id"] == man["shift_id"] for e in ev))
check("all event boxes exist in lock", all(e["box_id"] in arm for e in ev))

# rework boxes from cleaned failure events
rw = {e["box_id"] for e in ev if e["attempt_outcome"] == "rework_needed"}
check("62 rework boxes after dedup", len(rw) == 62, f"n={len(rw)}")
itt = Counter(arm[b] for b in rw)
check("ITT rework 17 model / 45 original", itt == Counter({"model": 17, "original": 45}), str(dict(itt)))

# receipts coverage and consistency
rcp_boxes = {r["box_id"] for r in rcpts}
check("134 receipts", len(rcpts) == 134)
check("receipt flags agree with cleaned events",
      all(int(r["rework_flag"]) == (1 if r["box_id"] in rw else 0) for r in rcpts))
missing = set(arm) - rcp_boxes
check("16 missing receipts, 8/8 by arm",
      len(missing) == 16 and Counter(arm[b] for b in missing) == Counter({"model": 8, "original": 8}),
      str(Counter(arm[b] for b in missing)))

# independent rate/bounds recompute per depot
def counts(d, g):
    boxes = [b for b in arm if depot[b] == d and arm[b] == g]
    n = len(boxes)
    m = sum(1 for b in boxes if b not in rcp_boxes)
    r = sum(1 for b in boxes if b in rw and b in rcp_boxes)
    return n, r, m

tot = {}
for g in ("model", "original"):
    n = 75  # 3 depots x 25 locked per-arm boxes
    r = sum(counts(d, g)[1] for d in ("main-store", "river-gallery", "west-arts"))
    m = sum(counts(d, g)[2] for d in ("main-store", "river-gallery", "west-arts"))
    tot[g] = (n, r, m)
check("pooled model 75 / obs16 / miss8 / worst24", tot["model"] == (75, 16, 8), str(tot["model"]))
check("pooled original 75 / obs44 / miss8 / worst52", tot["original"] == (75, 44, 8), str(tot["original"]))

m_worst = (tot["model"][1] + tot["model"][2]) / 75
o_obs = tot["original"][1] / 75
o_worst = (tot["original"][1] + tot["original"][2]) / 75
check("model worst 0.32", abs(m_worst - 0.32) < 1e-9, f"{m_worst}")
check("original observed 0.586666...", abs(o_obs - 44 / 75) < 1e-9)
check("GATE primary: coverage and model worst < original recorded",
      all(cov[(s, g)] > 0 for s in ("base", "corner", "left-rail", "right-rail")
          for g in ("model", "original")) and m_worst < o_obs,
      f"{m_worst:.4f} < {o_obs:.4f}")
check("GATE symmetric: model worst < original worst", m_worst < o_worst, f"{m_worst:.4f} < {o_worst:.4f}")

# substitution ledger invariants
subs = [r for r in iss if r["substituted"] == "1"]
check("4 substitutions all cross-group surplus",
      len(subs) == 4 and all(r["source_arm"] != r["assigned_arm"]
                             and r["allocation"] == "other_group_surplus" for r in subs))
check("each box has exactly one issuance", len(iss) == 150 and len({r["box_id"] for r in iss}) == 150)
# attribution rule: rework counted under assigned arm, never source arm
src_attr = Counter(r["source_arm"] for b in rw for r in iss if r["box_id"] == b)
check("naive source attribution would be 19/43",
      src_attr == Counter({"model": 19, "original": 43}), str(dict(src_attr)))

# result.json decision agrees
res = json.loads((OUT / "result.json").read_text(encoding="utf-8"))
check("result.json switch_decision true", res["gate"]["switch_decision"] is True)
check("result.json gate rates match recompute (6dp rounding)",
      abs(res["gate"]["model_worst_rate"] - round(m_worst, 6)) < 1e-12
      and abs(res["gate"]["original_observed_rate"] - round(o_obs, 6)) < 1e-12)

print("\nVERIFICATION", "ALL CHECKS PASSED" if ok else "HAS FAILURES")
raise SystemExit(0 if ok else 1)
