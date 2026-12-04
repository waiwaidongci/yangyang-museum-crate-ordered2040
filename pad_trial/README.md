# C42 获批模型领垫 vs 原领法 —— 换法试验核算

按题述规程对仓库 `tangshi-empty-crate-calibration-C42.csv` 同源确定性数据做的班次随机对照核算。
结论见 `out/换法结论与依据.md`，机器可读结果见 `out/result.json`。

## 一键复跑

```bash
bash run_pipeline.sh
```

使用 `/opt/solo2611/python/bin/python3`（numpy/scipy/scikit-learn 已就绪），以 `-I` 隔离模式运行。
两遍连跑产物逐字节一致；末步 `04_independent_check.py` 从原始台账 CSV 独立重算并校验 31 项不变量。

## 脚本与产物

| 文件 | 作用 |
|---|---|
| `01_explore.py` | 调用仓库 `backend/src/domain/algorithm.py`：官方评估（审批 RPS）+ 150 个已校准箱的分层 5 折 OOF 模型厚度；写 `out/explore_oof.json` |
| `02_build_ledger.py` | 按规程生成确定性班次台账：开班锁定分组/各站原领厚度/库存、领垫单、实领与跨组余垫改领、装配事件（晚到/重复/重试）、缺失回执；写 `out/ledger/`（含 `ledger_manifest.json` 与 SHA-256） |
| `03_analyze.py` | 清洗（去重、晚到归班、重试按箱折叠）、按原分组箱数算各展点返工率、缺回执 best/worst 边界、换法门槛判定；写 `out/result.json` 与 `out/换法结论与依据.md` |
| `05_split_sensitivity.py` | 1000 个随机平分种子下的分组基础错配波动；写 `out/split_sensitivity.json`（1000 次中模型无一不优于原领，差距 ≥11 箱） |
| `04_independent_check.py` | 不导入分析器，直接从 CSV 重算全部关键数字并核对清单哈希、门槛（31 项） |
| `out/ledger/*.csv` | `locked_assignment`（锁定分组与计划厚度）、`locked_station_legacy.json`、`pad_stock`、`pad_requisitions`、`pad_issuances`（实领）、`assembly_events`、`receipts` |

## 关键口径

- 试验总体 = C42 批次 180 行中 150 个 `observed=1`、有 `validated_tier` 的已校准空箱；30 个候排/待复查箱（含 2 个超支持域）按合同不进直接领垫对照。
- 展点 = `depot`（river-gallery / west-arts / main-store），展点内种子 `20261204` 随机平分，每展点 25 模型组 / 25 原领组。
- 站 = `foam_channel`（corner / left-rail / right-rail / base，四人交接台四站）；各站原领厚度开班冻结为该站校准档众数：base/right-rail=32mm、corner=20mm、left-rail=12mm。
- 返工判定（模拟实绩）= 实领档位 ≠ 校准验证档位；计数以清洗后装配记录/回执证据为准，返工按开班原随机分组（ITT）归集，与垫来源组无关。
- 缺回执 16 箱（两组各 8）：模型组最好 16/75=21.3%，最坏 24/75=32.0%；原领法已记 44/75=58.7%。
- 门槛：四站两组均有箱（满足）且模型最坏率 32.0% < 原领已记 58.7%（对称口径原领最坏 69.3% 亦高于模型最坏）→ **判定换法**。
- 分组稳健性：1000 个不同平分种子下，模型组计划错配 9–26 箱（中位 18），原领组 33–53 箱（中位 43），模型在全部 1000 次中均更少。

> 环境中没有运行中的 PostgreSQL/Redis/业务台账，运营层（库存、单据、事件、回执）按项目“所有资源和实绩均为模拟”的设定与题述规程用固定种子生成；所有核算规则严格按题述执行，且可由上述脚本完整复现。
