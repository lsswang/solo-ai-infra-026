"""合同常数、固定标识与确定性序列化工具。

所有模块与独立参照实现都从这里取同一组字面常数；参照实现刻意不导入本包的
统计函数，但常数按 CONTRACT.md 第 3/4 节逐字复制并在对照脚本中校验一致性。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

CONTRACT_VERSION = "ECO-ABUNDANCE-CONTRACT/1.0.0"

# 六个固定采样时点（顺序即合同顺序；T01 为变化基线，T06 为目标档）。
SLOTS: tuple[str, ...] = ("T01", "T02", "T03", "T04", "T05", "T06")
SLOT_INDEX: dict[str, int] = {s: i for i, s in enumerate(SLOTS)}
SLOT_DATES: dict[str, str] = {
    "T01": "2026-01-05",
    "T02": "2026-02-09",
    "T03": "2026-03-09",
    "T04": "2026-04-06",
    "T05": "2026-05-11",
    "T06": "2026-06-08",
}
BASELINE_SLOT = "T01"
TARGET_SLOT = "T06"

# 两档可信边界的正态临界值（合同字面量，禁止改用近似表）。
Z90 = 1.6448536269514722
Z95 = 1.959963984540054
TIERS: tuple[tuple[str, float], ...] = (("ci90", Z90), ("ci95", Z95))

# 判定阈值与退化保守底（CONTRACT.md 第 3/4 节）。
ACTION_TAU = 0.10
WATCH_TAU = 0.10
VAR_FLOOR = 1.0          # 单组时点 SE 的保守方差底（计数^2）
DIFF_VAR_FLOOR = 2.0     # 单组配对变化 SE 的保守差方差底

# 固定可重跑种子集合：40 颗。
SEED_BASE = 10_000
SEED_COUNT = 40
SEEDS: tuple[int, ...] = tuple(SEED_BASE + i for i in range(SEED_COUNT))

# 主合成面板规模下限：每组数 / 时点档数。
PANEL_GROUPS = 120
PANEL_SLOTS = 6

# 生成模型参数（与 generator.py 的真值口径一致，覆盖率验证使用）。
TREND_BY_SLOT = (10, 11, 12, 13, 14, 15)   # C_t，整数，超总体均值基准
ANOMALY_PROB = 0.04                          # 每个群组成为异常高站点的概率
ANOMALY_SHIFT = 30                           # 异常站点的固定抬升（整数）
SUPERPOP_SLOT_MEAN = tuple(c + ANOMALY_PROB * ANOMALY_SHIFT for c in TREND_BY_SLOT)
SUPERPOP_CHANGE = TREND_BY_SLOT[SLOT_INDEX[TARGET_SLOT]] - TREND_BY_SLOT[SLOT_INDEX[BASELINE_SLOT]]  # = 5.0

# 工作流固定日期（场景与签发台账使用，保证可重放）。
SIGN_DATE = "2026-06-15"
SIGN_ISSUED_AT = "2026-06-15T08:00:00Z"
SIGN_ISSUER = "ECO-PILOT-SIGNING-AUTHORITY"

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "data" / "samples"
PANEL_DIR = DATA_DIR / "panels"
SCENARIO_DIR = DATA_DIR / "scenarios"
ARTIFACT_DIR = REPO_ROOT / "artifacts"
REPORT_DIR = ARTIFACT_DIR / "reports"
SIGNING_DIR = ARTIFACT_DIR / "signing"
ARCHIVE_DIR = SIGNING_DIR / "archive"


def canonical_json(obj: Any) -> str:
    """确定性 JSON 序列化：键排序、无空格、UTF-8、不转义非 ASCII。"""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_obj(obj: Any) -> str:
    return sha256_text(canonical_json(obj))


def short_id(prefix: str, digest: str, length: int = 16) -> str:
    return f"{prefix}-{digest[:length]}"


def stable_round(value: float, ndigits: int = 6) -> float:
    """报告展示用舍入（仅影响序列化可读性；比较一律用未舍入值）。"""
    return round(float(value), ndigits)
