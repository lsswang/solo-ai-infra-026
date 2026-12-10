# 生态群组丰度：可复跑合成计数汇总与报告签发

针对题述事故的一套**本地可复跑**实现：林班每月对观测点重复访问、一次走访常被
两名记录员重复上传、少量站点异常高；旧报告把重复走访/重复上传当成更多独立
样本，还在空批上给出零宽区间。本仓库以一份公布的估计合同
（[`CONTRACT.md`](CONTRACT.md)，`ECO-ABUNDANCE-CONTRACT/1.0.0`）统一口径，
实现汇总、双实现对照、覆盖率核验与带闸门的报告签发。

- 纯 Python 标准库（Python ≥ 3.10），无网络、无外部数据、无第三方依赖；
  测试同时兼容 `unittest` 与 `pytest`（本机 pytest 8.3.5 下 22/22 通过）。
- 固定种子集合 `10000..10039`（40 颗），每颗 **120 组 × 6 个时间档**，
  含 67,990 行实际录入；另有 14 个人工固定资料。
- 整回合在本机（1 CPU）约 **3.1 s**（门禁 22 s），常驻集增量峰值约 **37 MiB**
  （门禁 64 MiB），见 [`artifacts/benchmark.json`](artifacts/benchmark.json)。

## 一键运行

```bash
bash run_all.sh                 # 生成样本 → 主管线 → 独立参照 → 验证/场景/覆盖率 → 单元测试
# 或
python3 scripts/run_all.py
python3 scripts/benchmark.py --runs 3   # 独立计时/测内存并按 22s/64MiB 门禁判定
```

分阶段命令：

```bash
python3 scripts/generate_fixed_samples.py   # 生成 data/samples 下全部固定样本与 manifest
python3 -m eco_abundance.cli pipeline       # 主实现汇总 → artifacts/reports/、reports_by_dataset.json
python3 tools/reference_recompute.py        # 独立参照重算 → artifacts/reference_results.json
python3 -m eco_abundance.cli verify         # 双实现对照 + 覆盖率 + 不变量 + 场景套件 → verification_report.json / VERIFICATION.md
python3 -m eco_abundance.cli scenarios      # 仅跑人工场景（10 项检查）
python3 -m unittest discover -s tests       # 22 个单元测试（或 pytest tests）
```

## 合同如何纠正三类统计错误

1. **精确重复计数**：按 `observation_id` 筛选 `state=="valid"` 的合法有效版本
   （`superseded/void` 排除），同观测同计数的多条上传精确归并为一条规范观测；
   冲突计数按 `version` 最大、`record_id` 字典序仲裁。重复上传只增加审计计数，
   不改变任何估计——40 个面板逐一注入全量重复行后，估计指纹 **40/40 逐位一致**。
2. **重复走访不是独立样本**：独立复制单位是**群组**。每组每档先把组内多次走访
   等权平均为 `m_g`，时点均值为各组等权平均；标准误
   `SE = sqrt(s_between² / G)`（`s_between²` 为组均值样本方差）。原始行数/规范
   观测数只作审计输出，绝不进入标准误。旧口径（所有 valid 行独立）在重复资料上
   宽度约为合同的 `1/√2`；40 面板 T06 宽度比中位数 **0.659**，量化了“可靠程度
   被说大”的方向与幅度。
3. **空批不缩边界**：某档 `G=0` 显式输出 `status="no_data"`、均值/边界全为
   `null`，并使 `scope_complete=false`、签发被拒；旧口径的 `[0,0]` 零宽行为在
   `legacy.py` 中保留为对照。仅 1 个组时输出 `single_group`，采用合同公布的整数
   计数方差底 `VAR_FLOOR=1.0`（变化量用 `DIFF_VAR_FLOOR=2.0`）给出保守非退化
   两档边界。

两档可信边界固定使用 `Z90=1.6448536269514722`、`Z95=1.959963984540054`；
更新判定基于 T01→T06 **配对组**相对变化的 95% 下界是否严格越过
`ACTION_TAU=0.10`（`action/watch/ok/insufficient_data` 四级报警）。

## 题述必验项与证据位置

| 要求 | 实现/脚本 | 实际记录（固定种子，非单次结论） |
| --- | --- | --- |
| 双实现按整数计数/群组/时点/合法版本重算，核均值、离散、两档边界 | `eco_abundance/stats.py` vs `tools/reference_recompute.py`（独立循环，不共享统计代码） | 54 个数据集 0 处不一致；全字段最大绝对误差 **7.1e-14**，最大相对误差 1.8e-15（`artifacts/verification_report.json` → `reconciliation`） |
| 40 种子实际覆盖率 | `eco_abundance/verification.py::coverage_study` | 每档均值 90% 覆盖 212/240=0.883、95% 227/240=0.946；配对变化 95% 37/40=0.925；逐种子表在 JSON |
| 同均值、不同组内变化 → 可解释区间区别 | `scenarios.py::contrast_dataset`（CONTRAST-STABLE/VARIABLE，每档均值精确 17） | 变化 95% 宽度 1.156 vs 6.539（**5.66×**）；组内跨时点 SD 比 4.90×；附中文解释（`scenario_report.json` → `contrast`） |
| 整体按已知因子缩放，相对尺度与报警级一致 | `scenarios.py::scale_dataset`（因子 7、13；含近阈值签发资料 ×7 样本文件） | 均值/SE/边界精确乘 k、方差乘 k²；相对变化、`Δ/SE`、alert、recommend 全一致；换回误差 ≤3.6e-15 |
| 同观测重复 / 空批不缩小边界 | `scenario_suite.run_invariants` + 40 面板注入实验 | 重复前后估计指纹逐位相等、半宽位相等；空批（省略或全 void）均 `no_data/null` |
| 只有一组 / 完全无数据的明确输出 | `EDGE-SINGLE-GROUP`、`EDGE-NO-DATA`、`EDGE-ALL-VOID` | 10/10 场景检查通过；无数据签发抛 `SigningRejected` |
| 新补观测只影响包含该组的报告 | `ISO-V1/ISO-V2`（仅 IS07/T03 补一条走访 12→均值 15） | 全范围指纹改变；排除 IS07 的 scope 指纹逐位不变；仅 IS07 scope 改变；v1 历史签发归档字节不变 |
| 单计数更正翻转近阈值结论 + 维持结果 | `SIGN-CASE-V1/V2`（SG004/T06 23→20，旧版 superseded、v2 valid） | 原始 `action`，95% 相对下界余量 **+0.00351**；更正后唯一组摘要变化，翻为 `watch`，余量 **−0.00167**；更正报告作为当前结果保留 |
| 依区域当日可维护状态签发；锁区后历史可查、无新签发 | `eco_abundance/signing.py` + 场景工作流 | `SIGN-REQ-001` 在 PA-SIGN/2026-06-15 可维护时签发 `SIGN-f7fd0c3e23b941f5`（sha256 封印可验）；更正后请求因结论不达标被拒；置 `maintainable=false` 后 `SIGN-REQ-003` 抛 `SigningBlocked` 并记台账；归档始终 1 份、可查看、字节未变 |
| 规模下限 | `generator.py` + `contract.SEEDS` | 40 种子 × 120 组 × 6 档；面板原始行 67,990；场景 14 个 |
| 22 s / 64 MiB | `scripts/benchmark.py`（子进程 + `/proc` RSS 采样） | 3 次运行墙钟 3.14–3.18 s；RSS 增量 31.9–36.8 MiB；`artifacts/benchmark.json` |
| 稳定排序 / 精确重复计数 / 固定样本脚本 | `model.entry_sort_key`、`resolve_observations`、`scripts/generate_fixed_samples.py` | 输入洗牌后排序结果不变（单元测试）；两次生成 data 与全部关键产物哈希一致 |

## 目录结构

```
CONTRACT.md                  估计合同（口径、公式、常数、判定、签发规则）
README.md
run_all.sh                   一键整回合
pyproject.toml
eco_abundance/
  contract.py                合同常数/固定种子/路径/确定性哈希
  model.py                   录入解析、稳定排序、合法版本与精确去重
  generator.py               40 颗种子的合成面板（含已知超总体真值）
  scenarios.py               14 个人工固定资料（对照/缩放/不变量/边界/隔离/签发）
  stats.py                   组聚类汇总、离散分解、两档边界、变化与报警
  reports.py                 报告构建、确定性 report_id/result_sha
  signing.py                 签发权威、可维护闸门、只追加台账与归档、封印校验
  legacy.py                  事故旧口径重建（仅作缺陷对照）
  scenario_suite.py          10 项端到端场景检查
  verification.py            双实现对照、覆盖率、面板不变量、VERIFICATION.md
  pipeline.py / cli.py       批量管线与命令行
scripts/
  generate_fixed_samples.py 固定样本脚本（可重放）
  run_all.py                 整回合编排 + 分阶段计时/RSS
  benchmark.py               22s/64MiB 基准
tools/
  reference_recompute.py     独立参照实现（只读实际录入 JSON，独立重算）
tests/                       22 个 unittest/pytest 用例
data/samples/
  manifest.json              种子清单、每文件哈希与审计计数
  panels/PANEL-10000..10039.json
  scenarios/*.json
artifacts/                   全部可检查产物（每次运行确定性重写）
  reports/RPT-*.json、reports_by_dataset.json
  reference_results.json
  verification_report.json、VERIFICATION.md
  scenario_report.json
  run_stats.json、benchmark.json
  signing/                   签发台账 ledger.jsonl、maintainability.json、archive/
  signing_isolation/、signing_edge/
```

## 复跑与核验口径

- 所有“随机”只来自 `random.Random(seed)`，种子集合固定；时间戳为确定性字符串，
  不读取系统时钟。已验证连续两次生成的 `data/samples` 整体哈希与关键产物哈希
  完全相同。
- 覆盖率是 40 种子 × 6 档共 240 个档级单位与 40 个变化单位的**聚合**结果，
  逐种子明细保存在 `verification_report.json -> coverage.per_seed`，不以单次
  运行结论代替。
- 两个实现的浮点求和顺序不同（主实现 `math.fsum` 两遍方差，参照直接求和），
  对照容差为 abs 1e-8 / rel 1e-10，实际误差边界见上表与 JSON。
