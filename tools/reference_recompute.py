#!/usr/bin/env python3
"""独立参照实现（second implementation / oracle）。

刻意不导入 ``eco_abundance.stats`` 的任何统计代码：本脚本只读取实际录入的
整数计数 JSON（data/samples 下全部固定样本），用最直接的字典与循环重新实现
CONTRACT.md 的合法版本归并、精确去重、组聚类均值/离散、两档边界与判定，
结果写入 artifacts/reference_results.json，供 scripts/run_verification.py 对照。

运行：python3 tools/reference_recompute.py
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))  # 仅用于定位；统计逻辑全部在本文件内独立完成

# --- 合同常数（与 eco_abundance/contract.py 逐字一致；验证脚本会交叉校验） ---
CONTRACT_VERSION = "ECO-ABUNDANCE-CONTRACT/1.0.0"
SLOTS = ["T01", "T02", "T03", "T04", "T05", "T06"]
SLOT_INDEX = {s: i for i, s in enumerate(SLOTS)}
BASELINE_SLOT = "T01"
TARGET_SLOT = "T06"
Z90 = 1.6448536269514722
Z95 = 1.959963984540054
ACTION_TAU = 0.10
VAR_FLOOR = 1.0
DIFF_VAR_FLOOR = 2.0

SAMPLES_GLOB = "data/samples/**/*.json"
OUT_PATH = REPO_ROOT / "artifacts" / "reference_results.json"


def canon_sha(obj) -> str:
    import hashlib
    text = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def stable_entries(rows):
    out = []
    for r in rows:
        out.append({
            "record_id": str(r["record_id"]),
            "observation_id": str(r["observation_id"]),
            "group_id": str(r["group_id"]),
            "slot": str(r["slot"]),
            "visit_seq": int(r.get("visit_seq", 1)),
            "count": int(r["count"]),
            "recorder_id": str(r.get("recorder_id", "UNKNOWN")),
            "version": int(r["version"]),
            "state": str(r["state"]),
            "uploaded_at": str(r.get("uploaded_at", "")),
        })
    out.sort(key=lambda e: (SLOT_INDEX[e["slot"]], e["group_id"], e["observation_id"],
                            e["visit_seq"], e["version"], e["record_id"]))
    return out


def resolve(rows):
    """独立实现的合法版本筛选 + 精确重复归并。返回 (canonical_list, audit)。"""
    entries = stable_entries(rows)
    audit = {"raw_rows": len(entries), "valid_rows": 0, "superseded_excluded": 0,
             "void_excluded": 0, "observation_ids": 0, "canonical_observations": 0,
             "exact_duplicate_collapsed": 0, "arbitrated_conflicts": 0,
             "observations_without_valid_version": 0}
    by_obs = {}
    for e in entries:
        if e["state"] == "superseded":
            audit["superseded_excluded"] += 1
        elif e["state"] == "void":
            audit["void_excluded"] += 1
        elif e["state"] == "valid":
            audit["valid_rows"] += 1
        by_obs.setdefault(e["observation_id"], []).append(e)
    audit["observation_ids"] = len(by_obs)

    canonical = []
    for obs_id in sorted(by_obs):
        obs_rows = by_obs[obs_id]
        eff = [e for e in obs_rows if e["state"] == "valid"]
        if not eff:
            audit["observations_without_valid_version"] += 1
            continue
        distinct_counts = {e["count"] for e in eff}
        if len(distinct_counts) == 1:
            kept = eff[0]
            audit["exact_duplicate_collapsed"] += len(eff) - 1
            canonical.append({"observation_id": obs_id, "group_id": kept["group_id"],
                              "slot": kept["slot"], "visit_seq": kept["visit_seq"],
                              "count": kept["count"], "duplicate_uploads": len(eff),
                              "arbitrated": False})
        else:
            winner = sorted(eff, key=lambda e: (-e["version"], e["record_id"]))[0]
            audit["arbitrated_conflicts"] += 1
            canonical.append({"observation_id": obs_id, "group_id": winner["group_id"],
                              "slot": winner["slot"], "visit_seq": winner["visit_seq"],
                              "count": winner["count"], "duplicate_uploads": len(eff),
                              "arbitrated": True})
    canonical.sort(key=lambda o: (SLOT_INDEX[o["slot"]], o["group_id"],
                                  o["visit_seq"], o["observation_id"]))
    audit["canonical_observations"] = len(canonical)
    return canonical, audit


def mean(xs):
    return sum(xs) / len(xs)


def var_sample(xs, m=None):
    if len(xs) < 2:
        return None
    if m is None:
        m = mean(xs)
    return sum((x - m) ** 2 for x in xs) / (len(xs) - 1)


def tier_bounds(c, se):
    return {
        "ci90": {"low": c - Z90 * se, "high": c + Z90 * se, "half_width": Z90 * se},
        "ci95": {"low": c - Z95 * se, "high": c + Z95 * se, "half_width": Z95 * se},
    }


def slot_result(slot, obs):
    by_group = {}
    for o in obs:
        by_group.setdefault(o["group_id"], []).append(o["count"])
    groups = sorted(by_group)
    gmeans = {g: mean([float(y) for y in by_group[g]]) for g in groups}
    within_ss = 0.0
    within_df = 0
    cmin = cmax = None
    nobs = 0
    for g in groups:
        ys = by_group[g]
        nobs += len(ys)
        gm = gmeans[g]
        within_ss += sum((y - gm) ** 2 for y in ys)
        within_df += len(ys) - 1
        for y in ys:
            cmin = y if cmin is None else min(cmin, y)
            cmax = y if cmax is None else max(cmax, y)
    G = len(groups)
    r = {"slot": slot, "group_count": G, "canonical_observations": nobs,
         "group_means": gmeans, "count_min": cmin, "count_max": cmax}
    if G == 0:
        r.update(status="no_data", mean=None, between_variance=None, between_sd=None,
                 within_variance=None, within_sd=None, se=None,
                 se_basis="unavailable_empty_batch", bound_basis="unavailable_empty_batch",
                 bounds=None, interval_width_ci95=None)
        return r
    mu = mean([gmeans[g] for g in groups])
    within_var = (within_ss / within_df) if within_df > 0 else None
    r["within_variance"] = within_var
    r["within_sd"] = math.sqrt(within_var) if within_var is not None else None
    if G == 1:
        se = math.sqrt(max(within_var if within_var is not None else 0.0, VAR_FLOOR))
        r.update(status="single_group", mean=mu, between_variance=None, between_sd=None,
                 se=se, se_basis="conservative_single_group_floor",
                 bound_basis="conservative_single_group_floor", bounds=tier_bounds(mu, se),
                 interval_width_ci95=2.0 * Z95 * se)
        return r
    bv = var_sample([gmeans[g] for g in groups], mu)
    se = math.sqrt(bv / G)
    r.update(status="ok", mean=mu, between_variance=bv, between_sd=math.sqrt(bv), se=se,
             se_basis="group_cluster_between_group_means", bound_basis="group_cluster_z",
             bounds=tier_bounds(mu, se), interval_width_ci95=2.0 * Z95 * se)
    return r


def change_result(slots_res):
    b = slots_res.get(BASELINE_SLOT)
    t = slots_res.get(TARGET_SLOT)
    empty = {"baseline_slot": BASELINE_SLOT, "target_slot": TARGET_SLOT,
             "paired_group_count": 0, "status": "no_pairs", "delta": None,
             "delta_variance": None, "se_delta": None, "bounds": None,
             "relative_delta": None, "relative_bounds": None,
             "baseline_mean_paired": None, "paired_deltas": {},
             "temporal_within_variance": None, "temporal_within_sd": None,
             "se_basis": "unavailable"}
    if b is None or t is None or b["status"] == "no_data" or t["status"] == "no_data":
        return empty
    bm, tm = b["group_means"], t["group_means"]
    paired = sorted(set(bm) & set(tm))
    if not paired:
        return empty
    deltas = {g: tm[g] - bm[g] for g in paired}
    delta = mean([deltas[g] for g in paired])
    base_mean = mean([bm[g] for g in paired])
    tvars = []
    for g in paired:
        series = [slots_res[s]["group_means"].get(g) for s in SLOTS]
        series = [x for x in series if x is not None]
        if len(series) >= 2:
            tvars.append(var_sample(series, mean(series)))
    twv = mean(tvars) if tvars else None
    out = {"baseline_slot": BASELINE_SLOT, "target_slot": TARGET_SLOT,
           "paired_group_count": len(paired), "paired_deltas": deltas,
           "baseline_mean_paired": base_mean,
           "temporal_within_variance": twv,
           "temporal_within_sd": math.sqrt(twv) if twv is not None else None}
    if base_mean <= 0:
        out.update(status="baseline_nonpositive", delta=delta, delta_variance=None,
                   se_delta=None, bounds=None, relative_delta=None, relative_bounds=None,
                   se_basis="indeterminate_relative_scale")
        return out
    Gp = len(paired)
    if Gp == 1:
        se = math.sqrt(DIFF_VAR_FLOOR)
        out.update(status="single_group", delta=delta, delta_variance=None, se_delta=se,
                   bounds=tier_bounds(delta, se),
                   relative_delta=delta / base_mean,
                   relative_bounds={k: {"low": v["low"] / base_mean, "high": v["high"] / base_mean,
                                        "half_width": v["half_width"] / base_mean}
                                    for k, v in tier_bounds(delta, se).items()},
                   se_basis="conservative_single_group_diff_floor")
        return out
    dv = var_sample([deltas[g] for g in paired], delta)
    se = math.sqrt(dv / Gp)
    abs_b = tier_bounds(delta, se)
    out.update(status="ok", delta=delta, delta_variance=dv, se_delta=se, bounds=abs_b,
               relative_delta=delta / base_mean,
               relative_bounds={k: {"low": v["low"] / base_mean, "high": v["high"] / base_mean,
                                    "half_width": v["half_width"] / base_mean}
                                for k, v in abs_b.items()},
               se_basis="paired_group_cluster")
    return out


def decision_result(slots_res, change, requested=SLOTS):
    missing = [s for s in requested if s not in slots_res or slots_res[s]["status"] == "no_data"]
    complete = not missing
    rel = change.get("relative_delta")
    rb = change.get("relative_bounds")
    if not complete or rel is None or rb is None:
        level, recommend, margin = "insufficient_data", False, None
    else:
        rlow = rb["ci95"]["low"]
        margin = rlow - ACTION_TAU
        if rlow > ACTION_TAU:
            level, recommend = "action", True
        elif rel > ACTION_TAU:
            level, recommend = "watch", False
        else:
            level, recommend = "ok", False
    return {"scope_complete": complete, "requested_slots": list(requested),
            "missing_slots": missing, "action_tau": ACTION_TAU, "alert_level": level,
            "recommend_update": recommend, "relative_change": rel,
            "relative_ci95_low": (rb["ci95"]["low"] if rb else None),
            "threshold_margin_ci95_low": margin}


def recompute_dataset(ds):
    entries = ds.get("entries", [])
    canonical, audit = resolve(entries)
    slots_res = {}
    for s in SLOTS:
        slots_res[s] = slot_result(s, [o for o in canonical if o["slot"] == s])
    change = change_result(slots_res)
    decision = decision_result(slots_res, change)
    return {
        "contract_version": CONTRACT_VERSION,
        "dataset_id": str(ds.get("dataset_id") or ds.get("id") or "UNKNOWN"),
        "dataset_sha256": canon_sha(ds),
        "area_id": ds.get("area_id"),
        "scope": {"area_id": ds.get("area_id"),
                  "group_ids": sorted({o["group_id"] for o in canonical}),
                  "slots": list(SLOTS)},
        "audit": audit,
        "scoped_canonical_observations": len(canonical),
        "slots": slots_res,
        "change": change,
        "decision": decision,
    }


def main():
    sample_dirs = [REPO_ROOT / "data" / "samples" / "panels",
                   REPO_ROOT / "data" / "samples" / "scenarios"]
    files = sorted(p for d in sample_dirs for p in d.glob("*.json") if p.is_file())
    if not files:
        print("reference: no sample files found", file=sys.stderr)
        return 1
    results = {}
    for path in files:
        with path.open("r", encoding="utf-8") as f:
            ds = json.load(f)
        res = recompute_dataset(ds)
        results[res["dataset_id"]] = res
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUT_PATH.open("w", encoding="utf-8") as f:
        json.dump({"contract_version": CONTRACT_VERSION, "implementations": "tools/reference_recompute.py",
                   "dataset_count": len(results), "results": results},
                  f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    print(f"reference recomputed {len(results)} datasets -> {OUT_PATH.relative_to(REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
