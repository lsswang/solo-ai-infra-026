"""合同统计口径：组聚类汇总、离散分解、两档边界与变化/报警判定。

独立参照实现 ``tools/reference_recompute.py`` 用直接循环重算同一公式；
本模块是生产实现，求和使用 ``math.fsum`` 以保证确定性与精度。
"""
from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

from .contract import (
    ACTION_TAU,
    BASELINE_SLOT,
    DIFF_VAR_FLOOR,
    SLOTS,
    TARGET_SLOT,
    TIERS,
    VAR_FLOOR,
    Z90,
    Z95,
)
from .model import CanonicalObs, DedupAudit, resolve_observations


def fmean(values: Sequence[float]) -> float:
    return math.fsum(values) / len(values)


def sample_variance(values: Sequence[float], mean: float | None = None) -> float:
    """ddof=1 样本方差（两遍、fsum）；调用方保证 len ≥ 2。"""
    if mean is None:
        mean = fmean(values)
    return math.fsum((x - mean) ** 2 for x in values) / (len(values) - 1)


def _bounds(center: float, se: float) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for name, z in TIERS:
        half = z * se
        out[name] = {"low": center - half, "high": center + half, "half_width": half}
    return out


def _slot_aggregate(slot: str, obs: list[CanonicalObs]) -> dict[str, Any]:
    """单个时点的组级汇总。obs 已限定到该时点且已通过去重。"""
    by_group: dict[str, list[int]] = {}
    for o in obs:
        by_group.setdefault(o.group_id, []).append(o.count)

    group_ids = sorted(by_group)
    group_means: dict[str, float] = {}
    within_ss = 0.0
    within_df = 0
    count_min: int | None = None
    count_max: int | None = None
    n_obs = 0
    for g in group_ids:
        ys = by_group[g]
        n_obs += len(ys)
        gm = fmean([float(y) for y in ys])
        group_means[g] = gm
        within_ss += math.fsum((y - gm) ** 2 for y in ys)
        within_df += len(ys) - 1
        for y in ys:
            count_min = y if count_min is None else min(count_min, y)
            count_max = y if count_max is None else max(count_max, y)

    G = len(group_ids)
    base: dict[str, Any] = {
        "slot": slot,
        "group_count": G,
        "canonical_observations": n_obs,
        "group_means": {g: group_means[g] for g in group_ids},
        "count_min": count_min,
        "count_max": count_max,
    }

    if G == 0:
        base.update(
            status="no_data",
            mean=None,
            between_variance=None,
            between_sd=None,
            within_variance=None,
            within_sd=None,
            se=None,
            se_basis="unavailable_empty_batch",
            bound_basis="unavailable_empty_batch",
            bounds=None,
            interval_width_ci95=None,
        )
        return base

    mean = fmean([group_means[g] for g in group_ids])
    within_var = (within_ss / within_df) if within_df > 0 else None
    within_sd = math.sqrt(within_var) if within_var is not None else None

    if G == 1:
        g = group_ids[0]
        conservative_var = max(within_var if within_var is not None else 0.0, VAR_FLOOR)
        se = math.sqrt(conservative_var)
        bounds = _bounds(mean, se)
        base.update(
            status="single_group",
            mean=mean,
            between_variance=None,
            between_sd=None,
            within_variance=within_var,
            within_sd=within_sd,
            se=se,
            se_basis="conservative_single_group_floor",
            bound_basis="conservative_single_group_floor",
            bounds=bounds,
            interval_width_ci95=2.0 * Z95 * se,
        )
        return base

    between_var = sample_variance([group_means[g] for g in group_ids], mean)
    between_sd = math.sqrt(between_var)
    se = math.sqrt(between_var / G)
    bounds = _bounds(mean, se)
    base.update(
        status="ok",
        mean=mean,
        between_variance=between_var,
        between_sd=between_sd,
        within_variance=within_var,
        within_sd=within_sd,
        se=se,
        se_basis="group_cluster_between_group_means",
        bound_basis="group_cluster_z",
        bounds=bounds,
        interval_width_ci95=2.0 * Z95 * se,
    )
    return base


def _change_aggregate(slot_reports: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """T01→T06 配对组变化（CONTRACT.md 第 4 节）。"""
    b = slot_reports.get(BASELINE_SLOT)
    t = slot_reports.get(TARGET_SLOT)
    empty = {
        "baseline_slot": BASELINE_SLOT,
        "target_slot": TARGET_SLOT,
        "paired_group_count": 0,
        "status": "no_pairs",
        "delta": None,
        "delta_variance": None,
        "se_delta": None,
        "bounds": None,
        "relative_delta": None,
        "relative_bounds": None,
        "baseline_mean_paired": None,
        "paired_deltas": {},
        "temporal_within_variance": None,
        "temporal_within_sd": None,
        "se_basis": "unavailable",
    }
    if b is None or t is None or b.get("status") == "no_data" or t.get("status") == "no_data":
        return empty

    bm: dict[str, float] = b["group_means"]
    tm: dict[str, float] = t["group_means"]
    paired = sorted(set(bm) & set(tm))
    if not paired:
        return empty

    deltas = {g: tm[g] - bm[g] for g in paired}
    delta = fmean([deltas[g] for g in paired])
    baseline_mean = fmean([bm[g] for g in paired])

    # 组内跨时点变化离散（解释“组内变化”的合同指标）：每组 6 档组均值的样本方差再平均。
    temporal_vars: list[float] = []
    for g in paired:
        series = [slot_reports[s]["group_means"].get(g) for s in SLOTS]
        series = [x for x in series if x is not None]
        if len(series) >= 2:
            temporal_vars.append(sample_variance(series, fmean(series)))
    temporal_within_var = fmean(temporal_vars) if temporal_vars else None
    temporal_within_sd = math.sqrt(temporal_within_var) if temporal_within_var is not None else None

    result: dict[str, Any] = {
        "baseline_slot": BASELINE_SLOT,
        "target_slot": TARGET_SLOT,
        "paired_group_count": len(paired),
        "paired_deltas": deltas,
        "baseline_mean_paired": baseline_mean,
        "temporal_within_variance": temporal_within_var,
        "temporal_within_sd": temporal_within_sd,
    }

    if baseline_mean <= 0:
        result.update(
            status="baseline_nonpositive",
            delta=delta,
            delta_variance=None,
            se_delta=None,
            bounds=None,
            relative_delta=None,
            relative_bounds=None,
            se_basis="indeterminate_relative_scale",
        )
        return result

    Gp = len(paired)
    if Gp == 1:
        se_delta = math.sqrt(DIFF_VAR_FLOOR)
        basis = "conservative_single_group_diff_floor"
        status = "single_group"
    else:
        var_d = sample_variance([deltas[g] for g in paired], delta)
        se_delta = math.sqrt(var_d / Gp)
        basis = "paired_group_cluster"
        status = "ok"

    abs_bounds = _bounds(delta, se_delta)
    rel_bounds = {
        name: {
            "low": ab["low"] / baseline_mean,
            "high": ab["high"] / baseline_mean,
            "half_width": ab["half_width"] / baseline_mean,
        }
        for name, ab in abs_bounds.items()
    }
    result.update(
        status=status,
        delta=delta,
        delta_variance=None if Gp == 1 else sample_variance(
            [deltas[g] for g in paired], delta
        ),
        se_delta=se_delta,
        bounds=abs_bounds,
        relative_delta=delta / baseline_mean,
        relative_bounds=rel_bounds,
        se_basis=basis,
    )
    return result


def _decision(slot_reports: dict[str, dict[str, Any]], change: dict[str, Any],
              requested_slots: Sequence[str]) -> dict[str, Any]:
    missing = [s for s in requested_slots
               if s not in slot_reports or slot_reports[s]["status"] == "no_data"]
    complete = not missing
    rel = change.get("relative_delta")
    rel_bounds = change.get("relative_bounds")

    if not complete or rel is None or rel_bounds is None:
        level = "insufficient_data"
        recommend = False
        margin_low95 = None
    else:
        r_point = rel
        r_low95 = rel_bounds["ci95"]["low"]
        margin_low95 = r_low95 - ACTION_TAU
        if r_low95 > ACTION_TAU:
            level = "action"
            recommend = True
        elif r_point > ACTION_TAU:
            level = "watch"
            recommend = False
        else:
            level = "ok"
            recommend = False

    return {
        "scope_complete": complete,
        "requested_slots": list(requested_slots),
        "missing_slots": missing,
        "action_tau": ACTION_TAU,
        "alert_level": level,
        "recommend_update": recommend,
        "relative_change": rel,
        "relative_ci95_low": (rel_bounds["ci95"]["low"] if rel_bounds else None),
        "threshold_margin_ci95_low": margin_low95,
    }


def aggregate_entries(
    entries: Iterable[dict[str, Any] | CanonicalObs],
    *,
    dataset_id: str,
    dataset_sha256: str,
    area_id: str | None = None,
    group_ids: Sequence[str] | None = None,
    slots: Sequence[str] = SLOTS,
    audit: DedupAudit | None = None,
) -> dict[str, Any]:
    """把原始录入行（或已归并观测）汇总成完整报告结果字典。

    ``group_ids`` 为 scope 白名单；None 表示数据中出现的全部组。
    """
    rows = list(entries)
    if rows and isinstance(rows[0], CanonicalObs):
        canonical = list(rows)  # 调用方已去重
        audit = audit or DedupAudit(raw_rows=len(canonical), canonical_observations=len(canonical))
    else:
        canonical, audit = resolve_observations(rows)  # type: ignore[arg-type]

    allowed_groups = set(group_ids) if group_ids is not None else None
    allowed_slots = set(slots)

    scoped = [
        o for o in canonical
        if o.slot in allowed_slots and (allowed_groups is None or o.group_id in allowed_groups)
    ]

    slot_reports: dict[str, dict[str, Any]] = {}
    for s in slots:
        obs_s = [o for o in scoped if o.slot == s]
        slot_reports[s] = _slot_aggregate(s, obs_s)

    change = _change_aggregate(slot_reports)
    decision = _decision(slot_reports, change, slots)

    # scope 内审计计数（基于过滤后的规范集合反推不了原始行，故保留全局审计并附 scope 计数）。
    return {
        "contract_version": "ECO-ABUNDANCE-CONTRACT/1.0.0",
        "dataset_id": dataset_id,
        "dataset_sha256": dataset_sha256,
        "area_id": area_id,
        "scope": {
            "area_id": area_id,
            "group_ids": sorted(allowed_groups) if allowed_groups is not None
            else sorted({o.group_id for o in scoped}),
            "slots": list(slots),
        },
        "audit": audit.as_dict() if isinstance(audit, DedupAudit) else audit,
        "scoped_canonical_observations": len(scoped),
        "slots": slot_reports,
        "change": change,
        "decision": decision,
    }
