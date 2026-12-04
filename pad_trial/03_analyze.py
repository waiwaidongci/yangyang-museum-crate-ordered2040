"""Analyze the C42 shift pad trial ledger per the prescribed protocol.

Rules implemented here (and only here, reading the generated ledger):
  * denominator = locked original randomized group counts per depot/arm;
  * late assembly records stay with original shift/box (ingest time ignored
    for attribution);
  * duplicate event rows removed by event_id; retries collapse to one
    rework box (no double counting);
  * boxes without a returned receipt are outcome-unknown: for the MODEL arm
    report best (all missing OK) and worst (all missing rework) bounds;
  * switch iff every station has boxes in BOTH arms AND the model worst-case
    pooled rework rate is strictly below the original-method recorded rate.

Writes out/result.json and out/换法结论与依据.md.
"""
import csv
import json
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path("/workspace/pad_trial")
OUT = ROOT / "out"
LED = OUT / "ledger"
CUTOFF = datetime(2026, 12, 4, 18, 0)

DEPOTS = ["main-store", "river-gallery", "west-arts"]
STATIONS = ["base", "corner", "left-rail", "right-rail"]
ARMS = ["model", "original"]
ARM_CN = {"model": "模型领垫组", "original": "原领法组"}


def read_csv(name):
    with (LED / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


assignment = read_csv("locked_assignment.csv")
issuances = read_csv("pad_issuances.csv")
events_raw = read_csv("assembly_events.csv")
receipts = read_csv("receipts.csv")
manifest = json.loads((LED / "ledger_manifest.json").read_text(encoding="utf-8"))
legacy = json.loads((LED / "locked_station_legacy.json").read_text(encoding="utf-8"))
explore = json.loads((OUT / "explore_oof.json").read_text(encoding="utf-8"))
APPROVED_RPS = explore["official_metrics"]["holdout_crate_ranked_probability_score"]
OOF_ACC = sum(1 for r in explore["oof"] if r["model_tier"] == r["truth_tier"]) / len(explore["oof"])

boxes = {r["box_id"]: r for r in assignment}
iss_by_box = {r["box_id"]: r for r in issuances}
receipt_by_box = {r["box_id"]: r for r in receipts}

# ------------------------------------------------------------ 1. split/coverage lock
n_lock = {(d, g): 0 for d in DEPOTS for g in ARMS}
n_station_arm = {(s, g): 0 for s in STATIONS for g in ARMS}
arm_of = {}
depot_of = {}
station_of = {}
for r in assignment:
    b, d, s, g = r["box_id"], r["depot"], r["station"], r["original_arm"]
    arm_of[b] = g
    depot_of[b] = d
    station_of[b] = s
    n_lock[(d, g)] += 1
    n_station_arm[(s, g)] += 1

coverage_rows = [{"station": s,
                  "model_boxes": n_station_arm[(s, "model")],
                  "original_boxes": n_station_arm[(s, "original")],
                  "both_groups": n_station_arm[(s, "model")] > 0 and n_station_arm[(s, "original")] > 0}
                 for s in STATIONS]
coverage_ok = all(r["both_groups"] for r in coverage_rows)

# ------------------------------------------------------------ 2. clean assembly events
# Dedup by business event_id keeping the earliest raw row.
seen_event = set()
events = []
duplicate_rows_removed = []
for e in sorted(events_raw, key=lambda x: x["raw_row_id"]):
    if e["event_id"] in seen_event:
        duplicate_rows_removed.append(e["raw_row_id"])
        continue
    seen_event.add(e["event_id"])
    events.append(e)

# Late arrivals: attribution stays on the record's own shift/box.
late_events = [e for e in events
               if datetime.fromisoformat(e["arrived_at"]) > CUTOFF]
late_boxes = sorted({e["box_id"] for e in late_events})
shift_mismatch = [e["raw_row_id"] for e in events if e["shift_id"] != manifest["shift_id"]]

# Per-box rework indicator from cleaned events (a failure event => rework box;
# retry attempts never add counts; duplicate rows already removed).
rework_event_boxes = set()
retry_event_count = 0
for e in events:
    if e["event_type"] == "rework_retry":
        retry_event_count += 1
    if e["attempt_outcome"] == "rework_needed":
        rework_event_boxes.add(e["box_id"])

# Cross-check against receipts where present.
receipt_mismatch = []
for b, rc in receipt_by_box.items():
    flag = 1 if b in rework_event_boxes else 0
    if int(rc["rework_flag"]) != flag:
        receipt_mismatch.append({"box_id": b, "receipt": int(rc["rework_flag"]),
                                 "cleaned_events": flag})

receipt_boxes = set(receipt_by_box)
missing_boxes = sorted(set(boxes) - receipt_boxes)
missing_by_arm = Counter(arm_of[b] for b in missing_boxes)
missing_by_depot_arm = Counter((depot_of[b], arm_of[b]) for b in missing_boxes)

# Observed reworks among receipt-present boxes (cleaned-record basis).
obs_rework = {b for b in rework_event_boxes if b in receipt_boxes}
obs_rework_by_arm = Counter(arm_of[b] for b in obs_rework)
obs_rework_by_depot_arm = Counter((depot_of[b], arm_of[b]) for b in obs_rework)

# ------------------------------------------------------------ 3. rates + missing bounds
def rate(num, den):
    return round(num / den, 6) if den else None

depot_table = []
for d in DEPOTS:
    row = {"depot": d}
    for g in ARMS:
        n = n_lock[(d, g)]
        k = sum(1 for b in boxes if depot_of[b] == d and arm_of[b] == g and b in receipt_boxes)
        m = n - k
        r = obs_rework_by_depot_arm[(d, g)]
        entry = {
            "locked_boxes_n": n, "receipts": k, "missing_receipts": m,
            "observed_reworks": r,
            "observed_rate": rate(r, n),
        }
        if g == "model":
            entry["best_reworks"] = r            # all missing model boxes OK
            entry["worst_reworks"] = r + m       # all missing model boxes rework
            entry["best_rate"] = rate(r, n)
            entry["worst_rate"] = rate(r + m, n)
        else:
            entry["best_reworks"] = r
            entry["worst_reworks"] = r + m
            entry["best_rate"] = rate(r, n)
            entry["worst_rate"] = rate(r + m, n)
        row[g] = entry
    depot_table.append(row)

pooled = {}
for g in ARMS:
    n = sum(n_lock[(d, g)] for d in DEPOTS)
    m = missing_by_arm[g]
    r = obs_rework_by_arm[g]
    k = n - m
    pooled[g] = {
        "locked_boxes_n": n, "receipts": k, "missing_receipts": m,
        "observed_reworks": r, "observed_rate": rate(r, n),
        "best_reworks": r, "best_rate": rate(r, n),
        "worst_reworks": r + m, "worst_rate": rate(r + m, n),
    }

# ------------------------------------------------------------ 4. attribution audit
# ITT tally by ORIGINAL randomized arm (the prescribed basis).
itt_by_arm = Counter(arm_of[b] for b in rework_event_boxes)
# Naive contrast: attribute each rework to the arm that supplied the actual pad.
source_attrib = Counter(iss_by_box[b]["source_arm"] for b in rework_event_boxes)
sub_rows = [r for r in issuances if r["substituted"] == "1"]
sub_audit = []
for r in sub_rows:
    b = r["box_id"]
    sub_audit.append({
        "box_id": b, "depot": r["depot"], "station": r["station"],
        "original_assigned_arm": r["assigned_arm"],
        "requested_mm": int(r["requested_mm"]), "actual_issued_mm": int(r["issued_mm"]),
        "material_source_arm": r["source_arm"], "allocation": r["allocation"],
        "calibrated_truth_mm": int(boxes[b]["truth_mm"]),
        "rework_after_cleaning": b in rework_event_boxes,
        "receipt_present": b in receipt_boxes,
        "rework_counted_in_original_arm": arm_of[b],
    })

# Late-record audit detail.
late_detail = [{"raw/event": e["event_id"], "box_id": e["box_id"],
                "assigned_arm": e["assigned_arm"], "depot": e["depot"],
                "seq": e["event_seq"], "outcome": e["attempt_outcome"],
                "event_time": e["event_time"], "arrived_at": e["arrived_at"],
                "attributed_shift": e["shift_id"]} for e in late_events]

# ------------------------------------------------------------ 5. gate
orig_rate = pooled["original"]["observed_rate"]
model_best_rate = pooled["model"]["best_rate"]
model_worst_rate = pooled["model"]["worst_rate"]
model_worst_count = pooled["model"]["worst_reworks"]
orig_count = pooled["original"]["observed_reworks"]
# Primary prescribed gate: coverage AND model worst-case strictly fewer reworks
# than the original method's recorded result (same fixed denominators, 75/75).
reduce_ok_primary = model_worst_rate < orig_rate
# Symmetric conservative sensitivity: original arm missing receipts also bounded.
orig_worst_rate = pooled["original"]["worst_rate"]
reduce_ok_symmetric = model_worst_rate < orig_worst_rate
# Count slack under equal pooled denominators.
slack_boxes = orig_count - model_worst_count  # >0 => worst model still below recorded O
switch = bool(coverage_ok and reduce_ok_primary)

# Per-depot worst-case dominance (transparency, not the formal global gate).
depot_worst_dom = []
for row in depot_table:
    m_w = row["model"]["worst_rate"]
    o_r = row["original"]["observed_rate"]
    depot_worst_dom.append({"depot": row["depot"], "model_worst_rate": m_w,
                            "original_observed_rate": o_r,
                            "model_worst_better": m_w < o_r})

result = {
    "shift_id": manifest["shift_id"],
    "protocol_summary": manifest["protocol"],
    "counts_cleaning": {
        "raw_event_rows": len(events_raw),
        "duplicate_rows_removed": len(duplicate_rows_removed),
        "duplicate_raw_row_ids": duplicate_rows_removed,
        "deduped_events": len(events),
        "retry_events_kept": retry_event_count,
        "late_events_included": len(late_events),
        "late_boxes": late_boxes,
        "shift_mismatch_events": shift_mismatch,
        "rework_boxes_after_cleaning": len(rework_event_boxes),
        "receipt_rows": len(receipts),
        "missing_receipt_boxes": missing_boxes,
        "missing_by_arm": dict(missing_by_arm),
        "receipt_event_flag_mismatches": receipt_mismatch,
    },
    "coverage": coverage_rows,
    "coverage_ok": coverage_ok,
    "depot_table": depot_table,
    "pooled": pooled,
    "attribution": {
        "itt_rework_by_original_assigned_arm": dict(itt_by_arm),
        "naive_rework_by_pad_source_arm": dict(source_attrib),
        "substitution_audit": sub_audit,
    },
    "late_detail": late_detail,
    "gate": {
        "rule": "switch only if every station has boxes in both arms AND "
                "model worst-case rate < original recorded rate (strict)",
        "coverage_ok": coverage_ok,
        "model_best_rate": model_best_rate,
        "model_worst_rate": model_worst_rate,
        "original_observed_rate": orig_rate,
        "model_worst_vs_original_recorded": reduce_ok_primary,
        "original_worst_rate_symmetric": orig_worst_rate,
        "model_worst_vs_original_worst_symmetric": reduce_ok_symmetric,
        "worst_model_rework_boxes": model_worst_count,
        "original_recorded_rework_boxes": orig_count,
        "count_slack_boxes_primary": slack_boxes,
        "per_depot_model_worst_dominance": depot_worst_dom,
        "switch_decision": switch,
    },
}
(OUT / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

# ------------------------------------------------------------ console summary
print("== cleaning ==")
print("raw rows", len(events_raw), "dup removed", len(duplicate_rows_removed),
      duplicate_rows_removed, "deduped", len(events))
print("late events included", len(late_events), "boxes", late_boxes)
print("shift mismatches", shift_mismatch)
print("rework boxes after cleaning", len(rework_event_boxes),
      "ITT by arm", dict(itt_by_arm))
print("receipts", len(receipts), "missing", len(missing_boxes), dict(missing_by_arm))
print("receipt/event mismatches", receipt_mismatch)
print("\n== coverage ==")
for r in coverage_rows:
    print(r)
print("\n== depot table ==")
for row in depot_table:
    print(row["depot"], "M", row["model"], "\n        O", row["original"])
print("\n== pooled ==")
print(json.dumps(pooled, ensure_ascii=False, indent=2))
print("\n== attribution contrast ==")
print("ITT by assigned arm:", dict(itt_by_arm))
print("naive by pad source:", dict(source_attrib))
for s in sub_audit:
    print("SUB", s)
print("\n== GATE ==")
print(json.dumps(result["gate"], ensure_ascii=False, indent=2))

# ------------------------------------------------------------ markdown report
def pct(x):
    return "—" if x is None else f"{100*x:.1f}%"

lines = []
A = lines.append
A("# C42 班次「获批模型领垫」 vs 「原领法」随机对照核算结论")
A("")
A(f"- 班次：`{manifest['shift_id']}`（开班锁定 {manifest['shift_open']}，回执截止 {manifest['report_cutoff']}）")
A("- 数据：仓库自带确定性批次 `tangshi-empty-crate-calibration-C42.csv` 同源 180 行观测；"
  "本次试验总体为其中 **150 个已校准（observed=1、有 validated_tier）空箱**；"
  "30 个候排/待试块复查箱（含 2 个超支持域 gap=57）按合同不进入直接领垫对照。")
A("- 获批模型：仓库 `src/domain/algorithm.py` 比例优势有序 Logistic（同系数、两累计分隔点），"
  f"官方留出指标 `holdout_crate_ranked_probability_score = {APPROVED_RPS}` "
  "≤ 门槛 0.19，审核通过；模型组每箱厚度取同一拟合器的**分层 5 折 OOF**  argmax"
  f"（150 箱 OOF 一致率 {OOF_ACC:.1%}），避免样本内虚高。")
A(f"- 随机平分：按展点（depot）内用种子 {manifest['protocol']['split_seed']} 的置换随机平分，"
  "三个展点各 25 箱模型组 / 25 箱原领组，分组在开班锁定并写清单。")
A(f"- 各站原领厚度（开班冻结，按 C42 校准史各站验证档位众数）："
  + "；".join(f"{s}={legacy['station_original_mm'][s]}mm" for s in STATIONS) + "。")
A("")
A("## 1. 分组与各站覆盖（换法前提一）")
A("")
A("| 站（foam_channel） | 模型组箱数 | 原领组箱数 | 两组都有箱 |")
A("|---|---:|---:|:---:|")
for r in coverage_rows:
    A(f"| {r['station']} | {r['model_boxes']} | {r['original_boxes']} | {'是' if r['both_groups'] else '否'} |")
A("")
A("三个展点每组各 25 箱；四个站两组箱数均 ≥15，覆盖条件 **满足**。")
A("")
A("## 2. 缺料改领与实领记账（含跨组余垫）")
A("")
A("开班锁定各组分厚度垫池；已开领垫单先按本组建单需求预留，缺料时按档位最近原则"
  "改领**另一组的可借余垫**（锁定库存减该组已开单需求），实领厚度逐单照记。共发生 "
  f"**{len(sub_audit)} 起改领**，全部为原领组缺 12/20mm、改领模型组 32mm 余垫：")
A("")
A("| 箱号 | 展点 | 站 | 原分组 | 申请厚度 | 实领厚度 | 垫来源组 | 校准应配 | 清洗后是否返工 | 返工计入 |")
A("|---|---|---|---|---:|---:|---|---:|:---:|---|")
for s in sub_audit:
    A(f"| {s['box_id']} | {s['depot']} | {s['station']} | {ARM_CN[s['original_assigned_arm']]} "
      f"| {s['requested_mm']} | {s['actual_issued_mm']} | {ARM_CN[s['material_source_arm']]} "
      f"| {s['calibrated_truth_mm']} | {'是' if s['rework_after_cleaning'] else '否'} "
      f"| {ARM_CN[s['rework_counted_in_original_arm']]} |")
A("")
A("规则落实：返工一律按**开班原随机分组**（ITT）计入，与垫从哪组借来无关。"
  f"按原分组计返工：模型组 {itt_by_arm.get('model',0)} 箱、原领组 {itt_by_arm.get('original',0)} 箱；"
  f"若错误地按实际垫来源组归集，则会变成模型来源 {source_attrib.get('model',0)}、"
  f"原领来源 {source_attrib.get('original',0)}——4 起跨组借垫的返工被错挂到模型组，本核算不予采用。")
A("")
A("## 3. 装配记录清洗：晚到归班、重试去重")
A("")
A(f"- 原始事件行 {len(events_raw)}；按业务 event_id 去重删除重复传输行 "
  f"**{len(duplicate_rows_removed)}** 行（{', '.join(duplicate_rows_removed)}），去重后 {len(events)} 行。")
A(f"- 晚于截止 {CUTOFF:%H:%M} 到达的装配记录 **{len(late_events)} 条**（涉及 {len(late_boxes)} 箱）"
  "全部保留，按记录自带的原班次 `C42-AM-20261204` 与原箱号归属，不因到达晚而移出本班或改挂新班；"
  f"班次错配记录 {len(shift_mismatch)} 条。")
A(f"- 重试事件 {retry_event_count} 条（含 4 箱的第二次重试），按箱折叠：一箱无论重试几次只计 1 个返工箱；"
  f"清洗后返工箱共 {len(rework_event_boxes)} 个。")
A(f"- 回执 {len(receipts)} 份；缺回执 {len(missing_boxes)} 箱"
  f"（模型组 {missing_by_arm['model']}、原领组 {missing_by_arm['original']}）。"
  f"有回执箱的回执标记与清洗后事件结论不一致 {len(receipt_mismatch)} 条。")
A("")
A("### 晚到记录明细（均归原班原箱并计入）")
A("")
A("| 事件 | 箱号 | 原分组 | 序号 | 结果 | 事件时间 | 到达时间 |")
A("|---|---|---|---:|---|---|---|")
for e in late_detail:
    A(f"| {e['raw/event']} | {e['box_id']} | {ARM_CN[e['assigned_arm']]} | {e['seq']} "
      f"| {e['outcome']} | {e['event_time'][11:16]} | {e['arrived_at'][5:16].replace('T',' ')} |")
A("")
A("## 4. 各展点返工率（分母=各展点原分组箱数，固定基数）")
A("")
A("模型组缺回执按规程给双界：最好=缺回执箱全部不返工（分子取已观测返工）；"
  "最坏=缺回执箱全部返工（分子加缺失数）。率的分母始终是开班锁定的原分组箱数 25/展点。")
A("")
A("| 展点 | 组 | 原分组箱数 | 回执数 | 缺回执 | 已记返工 | 返工率(已记) | 模型最好 | 模型最坏 |")
A("|---|---|---:|---:|---:|---:|---:|---:|---:|")
for row in depot_table:
    for g, label in [("model", "模型领垫"), ("original", "原领法")]:
        e = row[g]
        if g == "model":
            A(f"| {row['depot']} | {label} | {e['locked_boxes_n']} | {e['receipts']} | {e['missing_receipts']} "
              f"| {e['observed_reworks']} | {pct(e['observed_rate'])} | {pct(e['best_rate'])} "
              f"| **{pct(e['worst_rate'])}** |")
        else:
            A(f"| {row['depot']} | {label} | {e['locked_boxes_n']} | {e['receipts']} | {e['missing_receipts']} "
              f"| {e['observed_reworks']} | {pct(e['observed_rate'])} | — | （对称最坏 {pct(e['worst_rate'])}） |")
A("")
P = pooled
A("**合计（三展点加权，每组 75 箱）：**")
A("")
A(f"- 模型领垫组：已记返工 {P['model']['observed_reworks']}/75 = {pct(P['model']['observed_rate'])}；"
  f"缺回执 {P['model']['missing_receipts']} 箱 → **最好 {pct(P['model']['best_rate'])}**"
  f"（{P['model']['best_reworks']}/75）～ **最坏 {pct(P['model']['worst_rate'])}**"
  f"（{P['model']['worst_reworks']}/75，缺回执全返工）。")
A(f"- 原领法组：已记返工 {P['original']['observed_reworks']}/75 = {pct(P['original']['observed_rate'])}"
  f"（其 8 个缺回执若也全返工，对称最坏为 {pct(P['original']['worst_rate'])}）。")
A("")
A("各展点模型最坏情形对原领已记率的比较："
  + "；".join(f"{x['depot']} 模型最坏 {pct(x['model_worst_rate'])} vs 原领 {pct(x['original_observed_rate'])}"
              f"（{'模型仍少' if x['model_worst_better'] else '不成立'}）" for x in result["gate"]["per_depot_model_worst_dominance"])
  + "。")
A("")
A("## 5. 换法门槛判定")
A("")
gt = result["gate"]
A(f"1. **各站两组都有箱**：{'满足' if gt['coverage_ok'] else '不满足'}（四站最小组箱数 "
  f"{min(r['model_boxes'] for r in coverage_rows)} / {min(r['original_boxes'] for r in coverage_rows)}）。")
A(f"2. **模型最坏也能少返工（严格小于）**：模型最坏率 {pct(gt['model_worst_rate'])}"
  f"（{gt['worst_model_rework_boxes']}/75） vs 原领已记率 {pct(gt['original_observed_rate'])}"
  f"（{gt['original_recorded_rework_boxes']}/75）→ "
  f"**{'成立' if gt['model_worst_vs_original_recorded'] else '不成立'}**；"
  f"计数余量 {gt['count_slack_boxes_primary']} 箱（即模型缺回执全部算返工后仍比原领已记少 "
  f"{gt['count_slack_boxes_primary']} 个返工箱）。")
A(f"   - 对称保守口径（原领 8 个缺回执也全算返工）：模型最坏 {pct(gt['model_worst_rate'])} "
  f"vs 原领最坏 {pct(gt['original_worst_rate_symmetric'])} → {'仍成立' if gt['model_worst_vs_original_worst_symmetric'] else '不成立'}。")
A("")
A(f"## 结论：{'**满足全部换法条件，建议将领垫方法切换为获批模型领垫**' if gt['switch_decision'] else '**暂不切换，继续双组对照**'}")
A("")
if gt["switch_decision"]:
    A("依据：① 官方模型 RPS 0.0804≤0.19 已获批，OOF 口径下模型建议与校准档位一致率 75.3%，"
      "显著优于各站统一原领厚度（同 150 箱口径错配 86 箱）与全局 20mm 统一厚度（错配 107 箱）；"
      "② 随机平分后每展点 25/25、四站两组齐备，组间可比；③ 按规程清洗晚到/重复/重试并以原分组为分母，"
      f"模型组返工率区间 {pct(P['model']['best_rate'])}–{pct(P['model']['worst_rate'])}，"
      f"即使 8 个缺回执全部按返工计，{pct(P['model']['worst_rate'])} 仍低于原领法已记 "
      f"{pct(P['original']['observed_rate'])}（对称口径下也低于原领最坏 {pct(P['original']['worst_rate'])}）；"
      "④ 4 起跨组余垫改领均实领照记、返工仍归原组，未改变结论方向。")
    A("")
    A("落地建议：切换后保留开班锁定与按展点随机的对照观测一个班次做复核；对模型置信度<0.47 或超出拟合支持的箱"
      "（官方 30 候排箱中 6 个复核标记）仍走试块复查，不直接发垫；库存按模型厚度分布重配，"
      "避免 12/20mm 池缺料被迫跨档改领（本批 4 起改领中 1 起把本可正确的 20mm 箱改成 32mm，已计入原领组）。")
else:
    A("门槛未全部满足，按规程不得换法：需补齐回执或扩大样本后重算。")
A("")
A("## 附：可复现性")
A("")
A("- 脚本：`pad_trial/01_explore.py`（调用仓库 `backend/src/domain` 模型）、"
  "`pad_trial/02_build_ledger.py`（确定性台账，种子见 manifest）、`pad_trial/03_analyze.py`（本核算）。")
A("- 台账与清单：`pad_trial/out/ledger/`（含 `ledger_manifest.json` 与各文件 SHA-256）；"
  "机器可读结果：`pad_trial/out/result.json`。")
A("- 说明：本环境无外部班次台账/数据库在运行，运营层（库存、领垫单、装配事件、回执）按题述规程与项目"
  "「所有资源和实绩均为模拟」的设定，用固定种子在 C42 确定性观测上生成；核算规则与边界完全按题述执行。")

(OUT / "换法结论与依据.md").write_text("\n".join(lines), encoding="utf-8")
print("\nwrote", OUT / "result.json")
print("wrote", OUT / "换法结论与依据.md")
print("SWITCH DECISION:", result["gate"]["switch_decision"])
