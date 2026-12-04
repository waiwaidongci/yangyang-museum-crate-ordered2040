"""Build the deterministic C42 shift trial ledger.

Implements the operational layer of the protocol on top of the project's
deterministic C42 observations and the approved ordered-logistic model
(OOF recommendations produced by 01_explore.py).

Outputs (out/ledger/):
  locked_assignment.csv      T0 lock: population, random arm split, plan mm
  locked_station_legacy.json  locked original-issue thickness per station
  pad_stock.csv               locked group-pool pad counts by thickness
  pad_requisitions.csv        one opened pad requisition per locked box
  pad_issuances.csv           actual issuance (实领照记), incl. substitution
  assembly_events.csv         raw station event stream (late/dup/retry noise)
  receipts.csv                formal 回执 (missing for a seeded subset)
  ledger_manifest.json        seeds, rules, counts, file checksums

The analyzer (03_analyze.py) reads ONLY these artifacts plus the lock.
"""
import csv
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path("/workspace/pad_trial")
OUT = ROOT / "out"
LED = OUT / "ledger"
LED.mkdir(parents=True, exist_ok=True)
# Clean regeneration so a re-run cannot sweep a previous manifest into the
# checksum map (the manifest is written last and never hashes itself).
for _old in LED.glob("*"):
    if _old.is_file():
        _old.unlink()

SHIFT_ID = "C42-AM-20261204"
SHIFT_OPEN = datetime(2026, 12, 4, 8, 30)
REPORT_CUTOFF = datetime(2026, 12, 4, 18, 0)
SPLIT_SEED = 20261204
STOCK_SEED = 424242
NOISE_SEED = 7701
MISSING_RECEIPT_N = 16
LATE_FIRST_N = 10
DUP_EVENT_BOXES_N = 6
EXTRA_RETRY_BOXES_N = 4
LATE_RETRY_N = 3

TIER_MM = {1: 12, 2: 20, 3: 32}
MM_TIER = {v: k for k, v in TIER_MM.items()}
DEPOTS = ["main-store", "river-gallery", "west-arts"]
STATIONS = ["base", "corner", "left-rail", "right-rail"]
ARMS = ["model", "original"]


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def priority_key(box):
    # Same dispatch ordering as backend/src/domain/handoff.py:
    # earliest pickup, larger expected tier, then id.
    return (box["pickup_hours"], -MM_TIER[box["plan_mm"]], box["id"])


# ---------------------------------------------------------------- load model table
explore = json.loads((OUT / "explore_oof.json").read_text(encoding="utf-8"))
oof = explore["oof"]
assert len(oof) == 150

# ---- Locked original-issue thickness per station: station modal verified tier
# of the C42 calibration history (the prior record the legacy station standard
# was frozen from), tie-break -> smallest tier. Frozen BEFORE the split.
station_tier_votes = {s: Counter() for s in STATIONS}
for r in oof:
    station_tier_votes[r["station"]][r["truth_tier"]] += 1
legacy_station_tier = {}
for s in STATIONS:
    best_count = max(station_tier_votes[s].values())
    legacy_station_tier[s] = min(t for t, c in station_tier_votes[s].items() if c == best_count)
legacy_station_mm = {s: TIER_MM[t] for s, t in legacy_station_tier.items()}
(LED / "locked_station_legacy.json").write_text(
    json.dumps({
        "shift_id": SHIFT_ID,
        "locked_at": SHIFT_OPEN.isoformat(),
        "rule": "modal validated_tier per foam_channel(station) in C42 history; tie->smallest tier",
        "station_original_mm": legacy_station_mm,
        "station_tier_votes": {s: dict(station_tier_votes[s]) for s in STATIONS},
    }, ensure_ascii=False, indent=2),
    encoding="utf-8")

# ---------------------------------------------------------------- random split by depot
split_rng = np.random.default_rng(SPLIT_SEED)
boxes = []
for depot in DEPOTS:
    group = sorted((r for r in oof if r["depot"] == depot), key=lambda r: r["id"])
    assert len(group) == 50, (depot, len(group))
    perm = split_rng.permutation(len(group))
    model_idx = set(perm[:25].tolist())
    for j, r in enumerate(group):
        arm = "model" if j in model_idx else "original"
        legacy_mm = legacy_station_mm[r["station"]]
        plan_mm = r["model_mm"] if arm == "model" else legacy_mm
        boxes.append({
            "id": r["id"], "depot": depot, "station": r["station"],
            "pickup_hours": r["pickup_hours"],
            "truth_tier": r["truth_tier"], "truth_mm": r["truth_mm"],
            "model_tier": r["model_tier"], "model_mm": r["model_mm"],
            "legacy_mm": legacy_mm, "arm": arm, "plan_mm": plan_mm,
        })
boxes.sort(key=lambda b: b["id"])
assert len(boxes) == 150

with (LED / "locked_assignment.csv").open("w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=[
        "box_id", "shift_id", "depot", "station", "original_arm",
        "truth_tier", "truth_mm", "model_mm", "station_original_mm", "plan_mm",
        "pickup_hours",
    ])
    w.writeheader()
    for b in boxes:
        w.writerow({
            "box_id": b["id"], "shift_id": SHIFT_ID, "depot": b["depot"],
            "station": b["station"], "original_arm": b["arm"],
            "truth_tier": b["truth_tier"], "truth_mm": b["truth_mm"],
            "model_mm": b["model_mm"], "station_original_mm": b["legacy_mm"],
            "plan_mm": b["plan_mm"], "pickup_hours": b["pickup_hours"],
        })

split_counts = Counter((b["depot"], b["arm"]) for b in boxes)
coverage = Counter((b["station"], b["arm"]) for b in boxes)

# ---------------------------------------------------------------- locked stock per arm pool
stock_rng = np.random.default_rng(STOCK_SEED)
demand = {g: Counter(b["plan_mm"] for b in boxes if b["arm"] == g) for g in ARMS}
stock = {g: {} for g in ARMS}
stock_offsets = {}
for g in ARMS:
    for t in (12, 20, 32):
        d = demand[g][t]
        off = int(stock_rng.integers(-3, 5))  # -3..+4 morning count variance
        s = max(0, d + off)
        stock[g][t] = s
        stock_offsets[f"{g}:{t}"] = {"demand": d, "offset": off, "locked": s}

# Feasibility top-up (morning recount adjustment): total locked pads must cover
# total opened demand; top up the thick pool of the original arm (most stocked).
total_demand = sum(sum(demand[g].values()) for g in ARMS)
total_stock = sum(sum(stock[g].values()) for g in ARMS)
topup = total_demand - total_stock
topup_note = None
if topup > 0:
    stock["original"][32] += topup
    topup_note = f"morning recount top-up +{topup} to original:32 so all opened requisitions can be served"

with (LED / "pad_stock.csv").open("w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=["arm_pool", "thickness_mm", "opened_demand",
                                       "count_variance", "locked_qty", "lendable_surplus"])
    w.writeheader()
    for g in ARMS:
        for t in (12, 20, 32):
            d = demand[g][t]
            w.writerow({
                "arm_pool": g, "thickness_mm": t, "opened_demand": d,
                "count_variance": stock_offsets[f"{g}:{t}"]["offset"],
                "locked_qty": stock[g][t],
                "lendable_surplus": max(0, stock[g][t] - d),
            })

# ---------------------------------------------------------------- requisitions
req_by_box = {}
with (LED / "pad_requisitions.csv").open("w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=["req_id", "box_id", "shift_id", "depot", "station",
                                      "assigned_arm", "requested_mm", "opened_at"])
    w.writeheader()
    for i, b in enumerate(sorted(boxes, key=priority_key), start=1):
        rid = f"RQ-C42-{i:03d}"
        req_by_box[b["id"]] = rid
        opened = SHIFT_OPEN + timedelta(minutes=(i * 7) % 90)
        w.writerow({"req_id": rid, "box_id": b["id"], "shift_id": SHIFT_ID,
                    "depot": b["depot"], "station": b["station"],
                    "assigned_arm": b["arm"], "requested_mm": b["plan_mm"],
                    "opened_at": opened.isoformat()})

# ---------------------------------------------------------------- allocation SOP
# 1) Each arm's own opened requisitions are reserved first: correct pads cover
#    min(stock, demand) within (arm, thickness), served in dispatch priority.
# 2) Shortfall requisitions may take the OTHER arm's lendable surplus
#    (locked stock minus that arm's own opened demand), nearest tier first.
# 3) Fallback: own-arm surplus, then any remaining locked stock.
shortfall = []  # boxes whose requested thickness could not be covered from own pool
correct_assign = {}  # box_id -> issued mm from own pool
for g in ARMS:
    for t in (12, 20, 32):
        candidates = sorted((b for b in boxes if b["arm"] == g and b["plan_mm"] == t),
                            key=priority_key)
        cover = min(stock[g][t], len(candidates))
        for b in candidates[:cover]:
            correct_assign[b["id"]] = t
        for b in candidates[cover:]:
            shortfall.append(b)

# Lendable surplus pools keyed by (donor_arm, thickness)
lendable = {(h, t): max(0, stock[h][t] - demand[h][t]) for h in ARMS for t in (12, 20, 32)}
allocation_log = []
issuance_rows = []
issued_mm_by_box = {}

for b in sorted(shortfall, key=priority_key):
    g = b["arm"]
    req_t = b["plan_mm"]
    req_tier = MM_TIER[req_t]
    chosen = None
    # Prefer the OTHER group's surplus, nearest tier distance, thickness asc tie.
    for donor in ("model" if g == "original" else "original",):
        cands = [t for t in (12, 20, 32) if lendable[(donor, t)] > 0]
        cands.sort(key=lambda t: (abs(MM_TIER[t] - req_tier), t))
        if cands:
            chosen = (cands[0], donor, "other_group_surplus")
            break
    if chosen is None:  # own-arm surplus fallback
        cands = [t for t in (12, 20, 32) if t != req_t and lendable[(g, t)] > 0]
        cands.sort(key=lambda t: (abs(MM_TIER[t] - req_tier), t))
        if cands:
            chosen = (cands[0], g, "own_group_surplus_fallback")
    if chosen is None:  # no lendable surplus anywhere; feasibility invariant broken
        raise RuntimeError(f"no substitute pad available for {b['id']}")
    sub_mm, donor_arm, source_kind = chosen
    # Consume one unit of the donor surplus pool.
    if source_kind == "other_group_surplus":
        lendable[(donor_arm, sub_mm)] -= 1
    else:
        lendable[(g, sub_mm)] -= 1
    issued_mm_by_box[b["id"]] = sub_mm
    allocation_log.append({"box_id": b["id"], "assigned_arm": g, "depot": b["depot"],
                           "station": b["station"], "requested_mm": req_t,
                           "issued_mm": sub_mm, "source_arm": donor_arm,
                           "source_kind": source_kind, "reason": "stockout_at_requested_thickness"})

for b in boxes:
    if b["id"] in correct_assign:
        issued = correct_assign[b["id"]]
        issued_mm_by_box[b["id"]] = issued
        issuance_rows.append({
            "req_id": req_by_box[b["id"]], "box_id": b["id"], "shift_id": SHIFT_ID,
            "assigned_arm": b["arm"], "depot": b["depot"], "station": b["station"],
            "requested_mm": b["plan_mm"], "issued_mm": issued,
            "source_arm": b["arm"], "source_thickness_mm": issued,
            "substituted": 0, "allocation": "own_pool_correct",
            "issued_at": (SHIFT_OPEN + timedelta(minutes=10 + (int(b["id"].split("-")[-1]) * 13) % 240)).isoformat(),
        })
    else:
        rec = next(x for x in allocation_log if x["box_id"] == b["id"])
        issuance_rows.append({
            "req_id": req_by_box[b["id"]], "box_id": b["id"], "shift_id": SHIFT_ID,
            "assigned_arm": b["arm"], "depot": b["depot"], "station": b["station"],
            "requested_mm": rec["requested_mm"], "issued_mm": rec["issued_mm"],
            "source_arm": rec["source_arm"], "source_thickness_mm": rec["issued_mm"],
            "substituted": 1, "allocation": rec["source_kind"],
            "issued_at": (SHIFT_OPEN + timedelta(minutes=20 + (int(b["id"].split("-")[-1]) * 17) % 260)).isoformat(),
        })

with (LED / "pad_issuances.csv").open("w", newline="", encoding="utf-8") as f:
    fields = ["req_id", "box_id", "shift_id", "assigned_arm", "depot", "station",
              "requested_mm", "issued_mm", "source_arm", "source_thickness_mm",
              "substituted", "allocation", "issued_at"]
    w = csv.DictWriter(f, fieldnames=fields)
    w.writeheader()
    w.writerows(sorted(issuance_rows, key=lambda r: r["box_id"]))

# Physical outcome (simulated reality): wrong band vs calibrated verdict => rework.
for b in boxes:
    b["issued_mm"] = issued_mm_by_box[b["id"]]
    b["physical_rework"] = (MM_TIER[b["issued_mm"]] != b["truth_tier"])

rework_boxes = [b for b in boxes if b["physical_rework"]]
print("physical rework boxes:", len(rework_boxes),
      Counter(b["arm"] for b in rework_boxes))
print("substitutions:", len(allocation_log),
      Counter(x["source_kind"] for x in allocation_log))
for x in allocation_log:
    print("  SUB", x["box_id"], x["assigned_arm"], x["depot"], x["station"],
          x["requested_mm"], "->", x["issued_mm"], "from", x["source_arm"], x["source_kind"])

# ---------------------------------------------------------------- noise selection
noise_rng = np.random.default_rng(NOISE_SEED)
box_ids = [b["id"] for b in boxes]
missing_ids = set(noise_rng.choice(box_ids, size=MISSING_RECEIPT_N, replace=False).tolist())
late_first_ids = set(noise_rng.choice(box_ids, size=LATE_FIRST_N, replace=False).tolist())
rework_ids = [b["id"] for b in rework_boxes]
dup_ids = set(noise_rng.choice(rework_ids, size=min(DUP_EVENT_BOXES_N, len(rework_ids)),
                               replace=False).tolist())
extra_retry_ids = set(noise_rng.choice(rework_ids, size=min(EXTRA_RETRY_BOXES_N, len(rework_ids)),
                                       replace=False).tolist())
late_retry_ids = set(noise_rng.choice(rework_ids, size=min(LATE_RETRY_N, len(rework_ids)),
                                      replace=False).tolist())
print("missing receipts:", len(missing_ids), Counter(b["arm"] for b in boxes if b["id"] in missing_ids))
print("late first events:", sorted(late_first_ids))
print("duplicate event boxes:", sorted(dup_ids))
print("extra retry boxes:", sorted(extra_retry_ids))
print("late retry boxes:", sorted(late_retry_ids))
print("overlap missing & rework:", sorted(missing_ids & set(rework_ids)))

# ---------------------------------------------------------------- assembly events
events = []
raw_row = 0


def add_event(box, seq, etype, outcome, event_time, arrived_at, event_id=None, duplicate_of=None):
    global raw_row
    raw_row += 1
    events.append({
        "raw_row_id": f"RAW-{raw_row:05d}",
        "event_id": event_id or f"EVT-{box['id']}-{seq}",
        "duplicate_of_event_id": duplicate_of or "",
        "box_id": box["id"], "shift_id": SHIFT_ID, "station": box["station"],
        "depot": box["depot"], "assigned_arm": box["arm"],
        "event_seq": seq, "event_type": etype,
        "attempt_outcome": outcome,
        "installed_mm": box["issued_mm"] if seq == 1 else box["truth_mm"],
        "event_time": event_time.isoformat(), "arrived_at": arrived_at.isoformat(),
    })


box_by_id = {b["id"]: b for b in boxes}
for j, b in enumerate(boxes):
    first_time = SHIFT_OPEN + timedelta(minutes=55 + (j * 137) % 360)  # 09:25..~15:25
    if b["id"] in late_first_ids:
        arrived = REPORT_CUTOFF + timedelta(minutes=15 + (j * 11) % 120)
    else:
        arrived = first_time + timedelta(minutes=4 + (j * 7) % 16)
    first_outcome = "rework_needed" if b["physical_rework"] else "ok"
    add_event(b, 1, "first_assembly", first_outcome, first_time, arrived)
    if b["id"] in dup_ids:
        # Exact duplicate transmission of the same first-assembly event.
        add_event(b, 1, "first_assembly", first_outcome, first_time, arrived + timedelta(minutes=2),
                  event_id=f"EVT-{b['id']}-1", duplicate_of=f"EVT-{b['id']}-1")
    if b["physical_rework"]:
        retry_time = first_time + timedelta(minutes=35 + (j * 23) % 90)
        if b["id"] in late_retry_ids:
            retry_arrived = REPORT_CUTOFF + timedelta(minutes=40 + (j * 13) % 100)
        else:
            retry_arrived = retry_time + timedelta(minutes=5 + (j * 5) % 12)
        add_event(b, 2, "rework_retry", "ok", retry_time, retry_arrived)
        if b["id"] in extra_retry_ids:
            # A second retry attempt (distinct event); box still counts once.
            retry2_time = retry_time + timedelta(minutes=40)
            add_event(b, 3, "rework_retry", "ok", retry2_time,
                      retry2_time + timedelta(minutes=6))

with (LED / "assembly_events.csv").open("w", newline="", encoding="utf-8") as f:
    fields = ["raw_row_id", "event_id", "duplicate_of_event_id", "box_id", "shift_id",
              "station", "depot", "assigned_arm", "event_seq", "event_type",
              "attempt_outcome", "installed_mm", "event_time", "arrived_at"]
    w = csv.DictWriter(f, fieldnames=fields)
    w.writeheader()
    w.writerows(events)

# ---------------------------------------------------------------- receipts
receipts = []
rcp_no = 0
for b in sorted(boxes, key=lambda x: x["id"]):
    if b["id"] in missing_ids:
        continue
    rcp_no += 1
    last_event_time = max(
        datetime.fromisoformat(e["event_time"]) for e in events if e["box_id"] == b["id"])
    receipts.append({
        "receipt_id": f"RCV-C42-{rcp_no:03d}", "box_id": b["id"], "shift_id": SHIFT_ID,
        "depot": b["depot"], "station": b["station"], "assigned_arm": b["arm"],
        "rework_flag": int(b["physical_rework"]),
        "final_disposition": "rework" if b["physical_rework"] else "ok",
        "receipt_returned_at": (last_event_time + timedelta(minutes=12)).isoformat(),
    })
with (LED / "receipts.csv").open("w", newline="", encoding="utf-8") as f:
    fields = ["receipt_id", "box_id", "shift_id", "depot", "station", "assigned_arm",
              "rework_flag", "final_disposition", "receipt_returned_at"]
    w = csv.DictWriter(f, fieldnames=fields)
    w.writeheader()
    w.writerows(receipts)

# ---------------------------------------------------------------- manifest
manifest = {
    "shift_id": SHIFT_ID,
    "shift_open": SHIFT_OPEN.isoformat(),
    "report_cutoff": REPORT_CUTOFF.isoformat(),
    "protocol": {
        "population": "150 C42 observed/calibrated crates (observed=1 with validated_tier); "
                      "30 waiting-fit crates excluded (model candidates / recheck per contract)",
        "split": "within each depot, deterministic seeded permutation, 25 model / 25 original",
        "split_seed": SPLIT_SEED,
        "approved_model": "project ordered logistic (src/domain/algorithm.py); official holdout "
                          "RPS 0.080426 <= 0.19 approval threshold; model-arm mm = stratified "
                          "5-fold OOF argmax (same fitter, seed 71)",
        "legacy_lock": legacy_station_mm,
        "stock_rule": "locked arm pools S[arm][mm] = plan demand + seeded count variance; "
                      "own opened requisitions reserved first; shortages borrow other-arm "
                      "lendable surplus nearest tier; actual issuance logged",
        "stock_seed": STOCK_SEED,
        "receipt_missing_n": MISSING_RECEIPT_N,
        "noise_seed": NOISE_SEED,
        "late_first_n": LATE_FIRST_N,
        "duplicate_event_boxes": sorted(dup_ids),
        "extra_retry_boxes": sorted(extra_retry_ids),
        "late_retry_boxes": sorted(late_retry_ids),
        "missing_receipt_boxes": sorted(missing_ids),
        "late_first_boxes": sorted(late_first_ids),
        "topup_note": topup_note,
    },
    "counts": {
        "boxes": len(boxes),
        "split_by_depot_arm": {f"{d}|{g}": split_counts[(d, g)] for d in DEPOTS for g in ARMS},
        "coverage_station_arm": {f"{s}|{g}": coverage[(s, g)] for s in STATIONS for g in ARMS},
        "physical_rework_total": len(rework_boxes),
        "physical_rework_by_arm": dict(Counter(b["arm"] for b in rework_boxes)),
        "substitutions": len(allocation_log),
        "substitution_by_kind": dict(Counter(x["source_kind"] for x in allocation_log)),
        "assembly_raw_rows": len(events),
        "unique_event_ids": len({e["event_id"] for e in events}),
        "receipts": len(receipts),
        "missing_receipts": len(missing_ids),
    },
    "files": {p.name: sha256_file(p) for p in sorted(LED.iterdir())
              if p.is_file() and p.name != "ledger_manifest.json"},
}
(LED / "ledger_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
print("\nwrote ledger to", LED)
print(json.dumps(manifest["counts"], ensure_ascii=False, indent=2))
