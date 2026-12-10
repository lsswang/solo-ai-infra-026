"""事故中的旧口径（仅作对照基线，不是合同实现）。

旧报告的两类已确认错误在此显式复现，用于量化“把重复走访/重复上传算成更多
独立样本”以及“空批上缩小不确定范围”的后果：

1. 不做 observation 级去重与版本归并，把所有 ``state=="valid"`` 上传行都当作
   独立样本（两名记录员的精确重复、同组同时档的多次走访全部计入 n）；
2. 某时点没有合法行（空批）时，输出均值 0、标准误 0 的退化区间 ``[0,0]``，
   即把“没有采样”误报成“精确为零”。

本模块输出只进入验证报告的 ``bug_demonstration`` 段，绝不作为签发依据。
"""
from __future__ import annotations

import math
from typing import Any

from .contract import SLOTS, Z90, Z95


def legacy_slot(rows: list[dict[str, Any]], slot: str) -> dict[str, Any]:
    valid = [r for r in rows if r.get("slot") == slot and r.get("state") == "valid"]
    n = len(valid)
    if n == 0:
        # 旧系统空批行为：零均值、零方差、零宽区间（事故现象的重建）。
        return {"slot": slot, "legacy_n_rows": 0, "status": "legacy_empty_degenerate",
                "mean": 0.0, "variance": 0.0, "se": 0.0,
                "ci90": {"low": 0.0, "high": 0.0},
                "ci95": {"low": 0.0, "high": 0.0},
                "width_ci95": 0.0}
    ys = [int(r["count"]) for r in valid]
    m = sum(ys) / n
    var = sum((y - m) ** 2 for y in ys) / (n - 1) if n >= 2 else 0.0
    se = math.sqrt(var / n)
    return {"slot": slot, "legacy_n_rows": n, "status": "legacy_row_independent",
            "mean": m, "variance": var, "se": se,
            "ci90": {"low": m - Z90 * se, "high": m + Z90 * se},
            "ci95": {"low": m - Z95 * se, "high": m + Z95 * se},
            "width_ci95": 2.0 * Z95 * se}


def legacy_aggregate(dataset: dict[str, Any]) -> dict[str, Any]:
    rows = dataset.get("entries", [])
    return {"dataset_id": dataset.get("dataset_id"),
            "slots": {s: legacy_slot(rows, s) for s in SLOTS}}
