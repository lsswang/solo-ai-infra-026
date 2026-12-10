# 生态群组丰度估计与报告签发合同（ECO-ABUNDANCE-CONTRACT/1.0.0）

本合同是 `eco_abundance` 实现与独立参照实现 `tools/reference_recompute.py` 共同遵守的
唯一口径。所有合成样本由固定种子生成、可局部重跑；任何实现不得使用合同之外的自由度。

## 1. 数据模型与稳定排序

原始录入行（raw entry）为 JSON 对象，字段：

| 字段 | 含义 |
| --- | --- |
| `record_id` | 每行上传记录的唯一 ID（两名记录员重复上传时不同） |
| `observation_id` | 一次物理走访（同一观测）的逻辑 ID；重复上传与版本链共享 |
| `group_id` | 群组（林班/观测点群组）ID，独立复制单位 |
| `slot` | 采样时点，固定六档且有序：`T01 < T02 < T03 < T04 < T05 < T06` |
| `visit_seq` | 同一 `(group_id, slot)` 内不同物理走访的序号（重复走访） |
| `count` | 实际录入的非负整数计数 |
| `recorder_id` | 记录员 ID |
| `version` | 该逻辑观测的版本号（正整数） |
| `state` | 版本法律效力：`valid`（合法有效）/ `superseded`（被新版本取代）/ `void`（作废） |
| `uploaded_at` | 固定格式时间戳字符串（仅用于稳定排序 tie-break，不参与统计） |

排序一律使用 Python 稳定排序，键为
`(slot_index(slot), group_id, observation_id, visit_seq, version, record_id)`；
所有输出列表顺序由该键唯一确定，禁止依赖字典/集合迭代顺序。

## 2. 合法有效版本与精确去重（防重复计数）

对每个 `observation_id` 依次执行：

1. 仅保留 `state == "valid"` 的行；`superseded`、`void` 一律排除并计入审计计数
   （`superseded_excluded` / `void_excluded`）。
2. 对剩余有效行按 `count` 做**精确**归并：
   - 若所有有效行 `count` 完全相同（两名记录员上传同一观测的精确重复），只保留一条
     规范观测，`duplicate_uploads` 记为有效行数；
   - 若有效行计数不一致（冲突上传），按 `version` 最大、再按 `record_id` 字典序最小
     仲裁，保留唯一计数，`arbitrated_conflicts += 1`。
3. 每个 `observation_id` 至多产生一条规范观测 `CanonicalObs`。

因此：**同一合法观测的任意次精确重复上传，对汇总结果的影响与只录入一次逐位相同**
（规范集合完全一致）。不同 `observation_id` 即使 `(group, slot)` 相同，也属于
同组同时档的不同走访，保留为组内重复测量。

## 3. 汇总估计（按组聚类，组才是独立样本）

对每个报告范围（scope：一组 `group_id` 与六档时点的子集）、每个时点 `t`：

设该时点通过去重的规范观测按组归类。组 `g` 有 `n_g ≥ 1` 条走访计数
`y_g1 … y_gn_g`（整数），组内均值：

```
m_g = (1 / n_g) * Σ_k y_gk
```

各组等权（每组一票），时点均值（群体丰度估计）：

```
μ̂_t = (1 / G_t) * Σ_{g: n_g≥1} m_g          # G_t = 该时点合法组数
```

离散结果：

```
s_between² = Σ_g (m_g − μ̂_t)² / (G_t − 1)   # 组间方差（主离散结果），G_t ≥ 2
s_within²  = Σ_g Σ_k (y_gk − m_g)² / Σ_g (n_g − 1)   # 合并组内走访方差
```

标准误与两档可信边界（正态临界值为合同常数，两实现必须使用同一字面量）：

```
Z90 = 1.6448536269514722
Z95 = 1.959963984540054

SE_t   = sqrt(s_between² / G_t)               # G_t ≥ 2
CI90_t = μ̂_t ± Z90 * SE_t
CI95_t = μ̂_t ± Z95 * SE_t
```

重复走访只通过 `m_g` 进入组摘要，**永远不增加独立样本数 `G_t`**；
原始行数、规范观测数仅作为审计字段输出，不进入标准误。

### 退化情形的显式输出（不得制造虚假精度）

- `G_t == 0`（空批：该时点没有任何合法有效观测）：
  `status = "no_data"`，`mean/variance/se/bounds` 全部为 `null`，
  `bound_basis = "unavailable_empty_batch"`。**不得**输出 `[0,0]` 或任何有限窄区间。
- `G_t == 1`（只有一个组）：`status = "single_group"`；`between_variance = null`；
  采用合同公布的保守下限：

  ```
  VAR_FLOOR = 1.0            # 整数计数的最小方差底（计数²）
  SE_cons   = sqrt(max(s_within²（若无则 0）, VAR_FLOOR))
  CI90/CI95 = m_1 ± Z*SE_cons
  bound_basis = "conservative_single_group_floor"
  ```

  即单组也给出显式、保守、非退化的边界，并明确标注推断级别。

## 4. 丰度变化与更新判定（签发依据）

变化估计使用基线档 `T01` 与目标档 `T06` 的**配对组交集**
（两档都有合法观测的组 `P`，组数 `G_p`）：

```
d_g   = m_g(T06) − m_g(T01)
Δ̂     = mean_{g∈P} d_g
s_d²  = sample variance of d_g (ddof=1)
SE_Δ  = sqrt(s_d² / G_p)          # G_p ≥ 2
Δ_CI95 = Δ̂ ± Z95 * SE_Δ
B̂     = mean_{g∈P} m_g(T01)       # 配对基线均值（必须 > 0）
r̂     = Δ̂ / B̂                    # 相对变化
r_CI95_low = Δ_CI95_low / B̂
```

`G_p == 1` 时使用保守差方差底 `DIFF_VAR_FLOOR = 2.0`（两个整数组摘要之差的
最小保守方差）：`SE_Δ = sqrt(DIFF_VAR_FLOOR)`，并标注 `single_group`。
`B̂ ≤ 0` 时相对量与判定为 `indeterminate`。

报警级（只依赖尺度不变量）：

```
ACTION_TAU = 0.10     # 相对丰度变化行动阈值 10%
WATCH_TAU  = 0.10

alert_level:
  action             iff 范围完整 且 r_CI95_low > ACTION_TAU     # 严格越过阈值 → 可更新
  watch              iff 范围完整 且否则 r̂ > ACTION_TAU           # 点估计越线但严格边界未支撑
  ok                 范围完整且 r̂ ≤ ACTION_TAU
  insufficient_data  范围不完整或变化量无法估计（空批/无配对/基线非正），不得签发
recommend_update = (alert_level == "action")
```

范围完整 `scope_complete`：请求的全部六个时点在该 scope 内均为 `ok`
（每档至少 1 个合法组）。空批或缺失档使签发请求不可办理。

**尺度不变性**：所有计数整体乘以已知正因子 `k` 时，
`μ̂、m_g、Δ̂、SE、bounds` 均乘 `k`，方差乘 `k²`；
`r̂、r_CI、Δ̂/SE_Δ、alert_level、recommend_update` 保持不变。

## 5. 报告、范围隔离与签发

- 报告 ID 由 `sha256(canonical_json({contract_version, scope, dataset_sha256}))`
  前 16 位决定；报告结果另有 `result_sha256`。
- scope 显式列出 `area_id` 与 `group_ids`（稳定排序）。**新补观测只影响 scope
  包含该组的报告**；scope 外报告的结果哈希逐位不变。已签发报告为不可变归档，
  任何后续数据更正都不回写历史签发件，只产生新版本报告。
- 签发方 `SigningAuthority` 办理请求时消费：实际完成的采样范围
  （`scope_complete` 与各档计数）+ 相应估计 + 试点区域当日可维护状态
  `maintainable[area_id][date]`：
  - 范围不完整或估计缺失 → `SigningRejected("scope_incomplete")`；
  - 区域当日 `maintainable == false` → `SigningBlocked("area_not_maintainable")`，
    不产生新签发；
  - 通过则生成带 `sign_id`、`report_id`、`report_sha256`、合同版本、固定签发时间、
    确定性封印 `seal = sha256(canonical_json(payload))` 的签发件，写入只追加台账与
    归档目录；历史签发件始终可按 `sign_id`/`report_id` 查看。
- 数据更正（如仅更正一个有效群组计数）以**新版本合法行**实现：旧版本置
  `superseded`，新行 `state=valid`、`version+1`；规范层只有一个计数改变。

## 6. 固定种子集合与验证口径

- 种子集合固定为 `SEEDS = 10000 … 10039`（40 颗），每颗生成
  `G=120` 组 × `6` 时点的合成面板（含重复上传、版本更正、作废行与少量异常高站点）。
- 另有人工固定资料：同均值不同组内变化对照（`CONTRAST-STABLE/VARIABLE`）、
  尺度缩放、重复/空批不变量、单组/无数据边界、组隔离、签发更正工作流。
- 独立参照 `tools/reference_recompute.py` 只读取实际录入 JSON，用独立直接循环
  重算全部均值、离散与两档边界；验证记录 40 种子上的实际覆盖率与两实现间
  最大误差边界，输出到 `artifacts/`，不以单次运行结论为准。
