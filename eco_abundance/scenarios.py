"""人工固定资料：同均值不同组内变化对照、缩放、重复/空批、边界、组隔离、签发更正。

所有资料均为显式整数矩阵（不使用随机数），写入 ``data/samples/scenarios/``，
同时被管线、独立参照与场景校验消费。数值设计见各函数 docstring 与
``artifacts/scenario_report.json`` 中记录的实际区间。
"""
from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from .contract import SCENARIO_DIR, SIGN_DATE, SIGN_ISSUED_AT, SLOTS, SLOT_DATES

CONTRACT_VERSION = "ECO-ABUNDANCE-CONTRACT/1.0.0"

# ---------------------------------------------------------------------------
# 1) 同均值、不同组内变化对照
# ---------------------------------------------------------------------------
_CONTRAST_LEVELS = (10, 12, 14, 16, 18, 20, 22, 24)  # 均值 17，步长 2
_CONTRAST_SHIFTS = (0, 4, 8, 12, 16, 20)             # VARIABLE 各时点的组置换位移


def _contrast_entries(variant: str) -> list[dict[str, Any]]:
    """构造对照资料的原始录入行。

    STABLE：每组档位水平跨时点基本不动（仅有确定性 ±1 的三档循环抖动），
            T01→T06 配对差仅来自抖动（+1×16 组、−2×8 组），变化区间窄。
    VARIABLE：每个时点都是同一组水平多重集（故每档均值同为 17），但组在
            时点间按置换轮转，T01→T06 配对差为 +8×12 组、−8×12 组，
            组内（跨时点）变化剧烈，变化区间宽约 5 倍以上。
    两资料每个组-时点都有 3 条不同走访计数 [L-1,L,L+1]，组均值恰为 L。
    """
    entries: list[dict[str, Any]] = []
    g_count = 24
    for gi in range(g_count):
        gid = f"C{gi + 1:02d}"
        base_v = _CONTRAST_LEVELS[gi % 8]
        for ti, slot in enumerate(SLOTS):
            if variant == "STABLE":
                level = base_v + (((gi + 2 * ti) % 3) - 1)
            else:
                moved = (gi + _CONTRAST_SHIFTS[ti]) % g_count
                level = _CONTRAST_LEVELS[moved % 8]
            for k, count in enumerate((level - 1, level, level + 1), start=1):
                obs_id = f"O-CON-{variant}-{gid}-{slot}-V{k}"
                entries.append({
                    "record_id": f"R-CON-{variant}-{gid}-{slot}-V{k}",
                    "observation_id": obs_id,
                    "group_id": gid,
                    "slot": slot,
                    "visit_seq": k,
                    "count": count,
                    "recorder_id": f"REC-C{(gi % 6) + 1:02d}",
                    "version": 1,
                    "state": "valid",
                    "uploaded_at": f"{SLOT_DATES[slot]}T09:{(gi * 3 + k * 11) % 60:02d}:00Z",
                })
    return entries


def contrast_dataset(variant: str) -> dict[str, Any]:
    assert variant in ("STABLE", "VARIABLE")
    return {
        "dataset_id": f"CONTRAST-{variant}",
        "kind": "hand_contrast",
        "contract_version": CONTRACT_VERSION,
        "area_id": "PA-CONTRAST",
        "description": (
            "两组资料每一时点均值都精确等于 17（整数计数总和相同）；"
            "STABLE 组内跨时点变化小，VARIABLE 组水平随时点置换轮转、组内变化大。"
        ),
        "design": {
            "groups": 24,
            "slots": 6,
            "visits_per_group_slot": 3,
            "shared_slot_mean": 17,
            "stable_pair_deltas_t01_t06": {"+1": 16, "-2": 8},
            "variable_pair_deltas_t01_t06": {"+8": 12, "-8": 12},
        },
        "entries": _contrast_entries(variant),
    }


# ---------------------------------------------------------------------------
# 2) 签发更正工作流资料（数值经合同公式预先调定，处于阈值边缘）
# ---------------------------------------------------------------------------
_SIGN_G = 42
_SIGN_BASE_PAT = (-3, -2, -1, 0, 1, 2, 3)   # 均值 0，重复 6 次 → 基线均值恰为 20
_SIGN_HIGH_M_GROUPS = 8                       # 前 8 组 T06 变化为 +3，其余 +2
_SIGN_CORRECT_P_INDEX = 3                     # 第 4 组 SG004（基线 pat[3]=0 → T01=20）为被更正组
_SIGN_CORRECT_E = 3                           # T06 录入 23 → 更正 20
SIGN_CORRECTION_GROUP_ID = f"SG{_SIGN_CORRECT_P_INDEX + 1:03d}"
SIGN_CORRECTION_SLOT = "T06"


def _sign_baseline_counts() -> list[int]:
    return [20 + _SIGN_BASE_PAT[i % 7] for i in range(_SIGN_G)]


def _sign_change_pre() -> list[int]:
    d = [2] * _SIGN_G
    for i in range(_SIGN_HIGH_M_GROUPS):
        d[i] = 3
    return d


SIGN_WRONG_COUNT = (
    _sign_baseline_counts()[_SIGN_CORRECT_P_INDEX]
    + _sign_change_pre()[_SIGN_CORRECT_P_INDEX]
)
SIGN_CORRECTED_COUNT = SIGN_WRONG_COUNT - _SIGN_CORRECT_E


def signing_case_v1() -> dict[str, Any]:
    """更正前的签发请求资料：SG004 的 T06 录入为错误高值 23（合法有效版本 v1）。

    合同公式下（Z95 双侧严格边界，ACTION_TAU=0.10，配对基线均值 B=20）：
    更正前 r_point≈0.10952，r_CI95_low≈0.10351（action，余量约 +0.0035）；
    仅把 SG004/T06 计数 23→20 后：r_point≈0.10595（watch），
    r_CI95_low≈0.09833（跌破阈值），结论由可更新翻转为不可更新。
    """
    b = _sign_baseline_counts()
    d_pre = _sign_change_pre()
    entries: list[dict[str, Any]] = []
    for gi in range(_SIGN_G):
        gid = f"SG{gi + 1:03d}"
        for ti, slot in enumerate(SLOTS):
            if slot == "T01":
                count = b[gi]
            elif slot == "T06":
                count = b[gi] + d_pre[gi]
            else:
                # 中间档取基线 + 稳定 +2（不参与 T01→T06 变化判定，只保证范围完整）。
                count = b[gi] + 2
            obs_id = f"O-SIGN-{gid}-{slot}"
            entries.append({
                "record_id": f"R-SIGN-{gid}-{slot}-P",
                "observation_id": obs_id,
                "group_id": gid,
                "slot": slot,
                "visit_seq": 1,
                "count": count,
                "recorder_id": "REC-S01",
                "version": 1,
                "state": "valid",
                "uploaded_at": f"{SLOT_DATES[slot]}T10:00:00Z",
            })
    # 为两条与更正无关的观测追加精确重复上传（验证签发报告同样去重）。
    for gid, slot in (("SG001", "T02"), ("SG010", "T04")):
        obs_id = f"O-SIGN-{gid}-{slot}"
        orig = next(e for e in entries if e["observation_id"] == obs_id)
        entries.append({
            "record_id": f"R-SIGN-{gid}-{slot}-DUP",
            "observation_id": obs_id,
            "group_id": gid,
            "slot": slot,
            "visit_seq": 1,
            "count": orig["count"],
            "recorder_id": "REC-S02",
            "version": 1,
            "state": "valid",
            "uploaded_at": f"{SLOT_DATES[slot]}T10:41:00Z",
        })
    return {
        "dataset_id": "SIGN-CASE-V1",
        "kind": "signing_case_original",
        "contract_version": CONTRACT_VERSION,
        "area_id": "PA-SIGN",
        "signing": {"area_id": "PA-SIGN", "date": SIGN_DATE, "request_id": "SIGN-REQ-001"},
        "description": f"签发请求原始录入：{SIGN_CORRECTION_GROUP_ID}/{SIGN_CORRECTION_SLOT} "
                       f"为待更正的一个有效群组计数（{SIGN_WRONG_COUNT}）。",
        "correction_target": {"group_id": SIGN_CORRECTION_GROUP_ID,
                              "slot": SIGN_CORRECTION_SLOT,
                              "wrong_count": SIGN_WRONG_COUNT,
                              "corrected_count": SIGN_CORRECTED_COUNT},
        "entries": entries,
    }


def apply_single_count_correction(ds_v1: dict[str, Any]) -> dict[str, Any]:
    """对 v1 仅更正一个有效群组计数：旧版本置 superseded，追加合法 v2。

    只允许改变一个规范计数（SG004/T06：23→20）；返回新数据集（不修改入参）。
    """
    v2 = copy.deepcopy(ds_v1)
    v2["dataset_id"] = "SIGN-CASE-V2-CORRECTED"
    v2["kind"] = "signing_case_corrected"
    target = v2["correction_target"]
    gid, slot = target["group_id"], target["slot"]
    obs_id = f"O-SIGN-{gid}-{slot}"
    changed = 0
    new_entries: list[dict[str, Any]] = []
    for row in v2["entries"]:
        if row["observation_id"] == obs_id and row["state"] == "valid" and row["version"] == 1:
            row["state"] = "superseded"
            changed += 1
        new_entries.append(row)
    if changed != 1:
        raise RuntimeError(f"更正应恰好命中 1 条有效 v1 行，实际 {changed}")
    corrected = SIGN_CORRECTED_COUNT
    assert corrected == target["corrected_count"] == SIGN_CORRECTED_COUNT  # 20
    new_entries.append({
        "record_id": f"R-SIGN-{gid}-{slot}-C2",
        "observation_id": obs_id,
        "group_id": gid,
        "slot": slot,
        "visit_seq": 1,
        "count": corrected,
        "recorder_id": "REC-S01",
        "version": 2,
        "state": "valid",
        "uploaded_at": "2026-06-14T16:20:00Z",
    })
    v2["entries"] = new_entries
    v2["correction_applied"] = {
        "changed_canonical_counts": 1,
        "group_id": gid,
        "slot": slot,
        "from_count": target["wrong_count"],
        "to_count": corrected,
        "new_version": 2,
    }
    return v2


def signing_case_v2() -> dict[str, Any]:
    return apply_single_count_correction(signing_case_v1())


def scale_dataset(base: dict[str, Any], factor: int, *, dataset_id: str | None = None) -> dict[str, Any]:
    """把整体计数单位按已知正因子缩放（所有 count 乘 factor，仍为整数）。"""
    scaled = copy.deepcopy(base)
    scaled["dataset_id"] = dataset_id or f"{base['dataset_id']}-SCALE-K{factor}"
    scaled["kind"] = "scale_check"
    scaled["scale_factor"] = factor
    for row in scaled["entries"]:
        row["count"] = int(row["count"]) * factor
    return scaled


# ---------------------------------------------------------------------------
# 3) 重复 / 空批不变量资料
# ---------------------------------------------------------------------------
def _invariant_matrix() -> dict[tuple[str, str], int]:
    """8 组 × 6 档的确定性整数计数矩阵（含少量高值站点）。"""
    mat: dict[tuple[str, str], int] = {}
    for gi in range(8):
        gid = f"IV{gi + 1:02d}"
        for ti, slot in enumerate(SLOTS):
            base = 12 + (gi * 3 + ti * 2) % 9          # 12..20
            high = 26 if gi == 2 and slot in ("T05", "T06") else 0  # 异常高站点
            mat[(gid, slot)] = base + high + ((gi + ti) % 3)
    return mat


def invariant_clean() -> dict[str, Any]:
    mat = _invariant_matrix()
    entries = []
    for (gid, slot), count in sorted(mat.items(), key=lambda kv: (SLOTS.index(kv[0][1]), kv[0][0])):
        entries.append({
            "record_id": f"R-INV-{gid}-{slot}",
            "observation_id": f"O-INV-{gid}-{slot}",
            "group_id": gid,
            "slot": slot,
            "visit_seq": 1,
            "count": count,
            "recorder_id": "REC-I1",
            "version": 1,
            "state": "valid",
            "uploaded_at": f"{SLOT_DATES[slot]}T08:00:00Z",
        })
    return {
        "dataset_id": "INV-CLEAN",
        "kind": "invariant_clean",
        "contract_version": CONTRACT_VERSION,
        "area_id": "PA-INV",
        "description": "无重复、无空批的基线资料（8 组 × 6 档）。",
        "entries": entries,
    }


def invariant_duplicates() -> dict[str, Any]:
    """CLEAN 的每条合法观测都追加一条两名记录员的精确重复上传。"""
    base = invariant_clean()
    entries = list(base["entries"])
    for row in base["entries"]:
        entries.append({
            "record_id": f"{row['record_id']}-DUP2",
            "observation_id": row["observation_id"],
            "group_id": row["group_id"],
            "slot": row["slot"],
            "visit_seq": row["visit_seq"],
            "count": row["count"],
            "recorder_id": "REC-I2",
            "version": 1,
            "state": "valid",
            "uploaded_at": f"{SLOT_DATES[row['slot']]}T08:33:00Z",
        })
    return {
        "dataset_id": "INV-DUP",
        "kind": "invariant_duplicates",
        "contract_version": CONTRACT_VERSION,
        "area_id": "PA-INV",
        "description": "每条观测均有第二记录员的精确重复上传；规范集合应与 INV-CLEAN 完全一致。",
        "entries": entries,
    }


def invariant_empty_omit() -> dict[str, Any]:
    """T04 整档无任何录入（空批）。"""
    base = invariant_clean()
    base["dataset_id"] = "INV-EMPTY-OMIT"
    base["kind"] = "invariant_empty"
    base["description"] = "T04 空批：该时点没有任何录入行。"
    base["entries"] = [e for e in base["entries"] if e["slot"] != "T04"]
    return base


def invariant_empty_void() -> dict[str, Any]:
    """T04 有录入但全部为作废版本（无合法有效版本）。"""
    base = invariant_clean()
    base["dataset_id"] = "INV-EMPTY-VOID"
    base["kind"] = "invariant_empty_void"
    base["description"] = "T04 录入行全部 state=void，合法口径下为空批。"
    for e in base["entries"]:
        if e["slot"] == "T04":
            e["state"] = "void"
            e["record_id"] = f"{e['record_id']}-VOID"
    return base


# ---------------------------------------------------------------------------
# 4) 单组 / 完全无数据边界
# ---------------------------------------------------------------------------
def edge_single_group() -> dict[str, Any]:
    entries = []
    visit_counts = {
        "T01": (10, 11, 12),
        "T02": (12, 13, 13),
        "T03": (14, 14, 15),
        "T04": (11, 12, 13),
        "T05": (15, 16, 17),
        "T06": (18, 19, 20),
    }
    for ti, slot in enumerate(SLOTS):
        for k, count in enumerate(visit_counts[slot], start=1):
            entries.append({
                "record_id": f"R-SOLO-{slot}-V{k}",
                "observation_id": f"O-SOLO-{slot}-V{k}",
                "group_id": "SOLO-1",
                "slot": slot,
                "visit_seq": k,
                "count": count,
                "recorder_id": "REC-SOLO",
                "version": 1,
                "state": "valid",
                "uploaded_at": f"{SLOT_DATES[slot]}T08:0{k}:00Z",
            })
    return {
        "dataset_id": "EDGE-SINGLE-GROUP",
        "kind": "edge_single_group",
        "contract_version": CONTRACT_VERSION,
        "area_id": "PA-EDGE",
        "description": "全资料只有一个群组 SOLO-1（每档 3 次走访）；必须显式 single_group 保守边界。",
        "entries": entries,
    }


def edge_no_data() -> dict[str, Any]:
    return {
        "dataset_id": "EDGE-NO-DATA",
        "kind": "edge_no_data",
        "contract_version": CONTRACT_VERSION,
        "area_id": "PA-EDGE",
        "description": "完全没有任何录入行。",
        "entries": [],
    }


def edge_all_void() -> dict[str, Any]:
    ds = edge_single_group()
    ds["dataset_id"] = "EDGE-ALL-VOID"
    ds["kind"] = "edge_all_void"
    ds["description"] = "所有录入行均作废：合法口径下完全无数据。"
    for e in ds["entries"]:
        e["state"] = "void"
        e["record_id"] = f"{e['record_id']}-V"
    return ds


# ---------------------------------------------------------------------------
# 5) 组隔离：新补观测只影响包含该组的报告
# ---------------------------------------------------------------------------
def isolation_v1() -> dict[str, Any]:
    """10 组的清晰上升面板：T01 计数 10..12，T06 每组 +5/+6（配对变化窄、
    95% 相对下界远高于 10% 阈值，故全范围报告为 action，可用于历史签发冻结）。
    IS07（gi=6）T03 原有唯一走访计数恰为 12。"""
    entries = []
    for gi in range(10):
        gid = f"IS{gi + 1:02d}"
        t01 = 10 + (gi % 3)
        d_t06 = 5 + (gi % 2)
        for ti, slot in enumerate(SLOTS):
            if slot == "T01":
                count = t01
            elif slot == "T06":
                count = t01 + d_t06
            else:
                # 中间档按线性进度取整，仅保证六档范围完整。
                count = t01 + round(d_t06 * ti / 5)
            entries.append({
                "record_id": f"R-ISO-{gid}-{slot}",
                "observation_id": f"O-ISO-{gid}-{slot}",
                "group_id": gid,
                "slot": slot,
                "visit_seq": 1,
                "count": int(count),
                "recorder_id": "REC-ISO",
                "version": 1,
                "state": "valid",
                "uploaded_at": f"{SLOT_DATES[slot]}T08:00:00Z",
            })
    return {
        "dataset_id": "ISO-V1",
        "kind": "isolation_before",
        "contract_version": CONTRACT_VERSION,
        "area_id": "PA-ISO",
        "description": "10 个组的清晰上升基线资料；IS07/T03 仅有 1 条走访计数 12。",
        "entries": entries,
    }


def isolation_v2() -> dict[str, Any]:
    ds = copy.deepcopy(isolation_v1())
    ds["dataset_id"] = "ISO-V2-NEW-OBS"
    ds["kind"] = "isolation_after"
    ds["description"] = "仅为 IS07 新补一条 T03 走访观测（计数与原走访不同）。"
    target = next(e for e in ds["entries"] if e["group_id"] == "IS07" and e["slot"] == "T03")
    ds["entries"].append({
        "record_id": "R-ISO-IS07-T03-V2-NEW",
        "observation_id": "O-ISO-IS07-T03-V2",
        "group_id": "IS07",
        "slot": "T03",
        "visit_seq": 2,
        "count": target["count"] + 6,
        "recorder_id": "REC-ISO-2",
        "version": 1,
        "state": "valid",
        "uploaded_at": "2026-05-20T11:00:00Z",
    })
    return ds


def all_scenario_datasets() -> list[dict[str, Any]]:
    return [
        contrast_dataset("STABLE"),
        contrast_dataset("VARIABLE"),
        signing_case_v1(),
        signing_case_v2(),
        scale_dataset(signing_case_v1(), 7),
        invariant_clean(),
        invariant_duplicates(),
        invariant_empty_omit(),
        invariant_empty_void(),
        edge_single_group(),
        edge_no_data(),
        edge_all_void(),
        isolation_v1(),
        isolation_v2(),
    ]


def write_scenario_samples(out_dir: str | Path = SCENARIO_DIR) -> list[Path]:
    import json
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for ds in all_scenario_datasets():
        path = out / f"{ds['dataset_id']}.json"
        with path.open("w", encoding="utf-8") as f:
            json.dump(ds, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
        paths.append(path)
    return paths
