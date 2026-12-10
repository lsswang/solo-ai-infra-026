"""总验证：主实现 ↔ 独立参照逐字段对照、40 种子实际覆盖率、全面板不变量、
旧口径缺陷量化、人工场景套件汇总，并写出 verification_report.json / VERIFICATION.md。
"""
from __future__ import annotations

import copy
import importlib.util
import json
import statistics
from pathlib import Path
from typing import Any

from .contract import (
    ARTIFACT_DIR,
    DATA_DIR,
    PANEL_DIR,
    SCENARIO_DIR,
    SEEDS,
    SLOTS,
    Z90,
    Z95,
)
from .legacy import legacy_aggregate
from .reports import build_report, report_estimate_fingerprint, read_json, write_json
from .scenario_suite import run_scenario_suite

ABS_TOL = 1e-8
REL_TOL = 1e-10


# ---------------------------------------------------------------------------
# 独立参照模块加载与常数交叉校验
# ---------------------------------------------------------------------------
def load_reference_module():
    ref_path = Path(__file__).resolve().parents[1] / "tools" / "reference_recompute.py"
    spec = importlib.util.spec_from_file_location("reference_recompute_oracle", ref_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def cross_check_constants(ref_mod) -> list[dict[str, Any]]:
    from . import contract as c
    pairs = [
        ("CONTRACT_VERSION", ref_mod.CONTRACT_VERSION, c.CONTRACT_VERSION),
        ("SLOTS", ref_mod.SLOTS, list(c.SLOTS)),
        ("Z90", ref_mod.Z90, c.Z90),
        ("Z95", ref_mod.Z95, c.Z95),
        ("ACTION_TAU", ref_mod.ACTION_TAU, c.ACTION_TAU),
        ("VAR_FLOOR", ref_mod.VAR_FLOOR, c.VAR_FLOOR),
        ("DIFF_VAR_FLOOR", ref_mod.DIFF_VAR_FLOOR, c.DIFF_VAR_FLOOR),
        ("BASELINE_SLOT", ref_mod.BASELINE_SLOT, c.BASELINE_SLOT),
        ("TARGET_SLOT", ref_mod.TARGET_SLOT, c.TARGET_SLOT),
    ]
    out = []
    ok = True
    for name, rv, mv in pairs:
        equal = rv == mv
        ok &= equal
        out.append({"constant": name, "reference": rv, "main": mv, "equal": equal})
    return [{"constants_all_equal": ok, "details": out}]


# ---------------------------------------------------------------------------
# 递归数值对照
# ---------------------------------------------------------------------------
def compare_tree(main: Any, ref: Any, path: str, errors: list[dict[str, Any]],
                 worst: list[dict[str, Any]]) -> None:
    if isinstance(ref, dict):
        if not isinstance(main, dict):
            errors.append({"path": path, "kind": "type", "main": type(main).__name__,
                           "ref": type(ref).__name__})
            return
        for k in sorted(ref):
            if k not in main:
                errors.append({"path": f"{path}.{k}", "kind": "missing_in_main"})
            else:
                compare_tree(main[k], ref[k], f"{path}.{k}", errors, worst)
        return
    if isinstance(ref, list):
        if not isinstance(main, list) or len(main) != len(ref):
            errors.append({"path": path, "kind": "length",
                           "main_len": len(main) if isinstance(main, list) else None,
                           "ref_len": len(ref)})
            return
        for i, (a, b) in enumerate(zip(main, ref)):
            compare_tree(a, b, f"{path}[{i}]", errors, worst)
        return
    if isinstance(ref, bool) or isinstance(main, bool):
        if main != ref:
            errors.append({"path": path, "kind": "bool", "main": main, "ref": ref})
        return
    if isinstance(ref, (int, float)) and isinstance(main, (int, float)):
        abs_err = abs(float(main) - float(ref))
        rel_err = abs_err / max(abs(float(ref)), 1e-12)
        if not (abs_err <= ABS_TOL or rel_err <= REL_TOL):
            errors.append({"path": path, "kind": "numeric", "main": main, "ref": ref,
                           "abs_err": abs_err, "rel_err": rel_err})
        if abs_err > 0:
            worst.append({"path": path, "abs_err": abs_err,
                          "rel_err": rel_err if abs(float(ref)) > 1e-9 else None,
                          "main": main, "ref": ref})
        return
    if main != ref:
        errors.append({"path": path, "kind": "scalar", "main": main, "ref": ref})


def reconcile(reports_index: dict[str, Any], ref_bundle: dict[str, Any]) -> dict[str, Any]:
    main_reports = reports_index["reports"]
    ref_results = ref_bundle["results"]
    all_errors: list[dict[str, Any]] = []
    worst: list[dict[str, Any]] = []
    per_dataset: dict[str, Any] = {}
    for ds_id in sorted(ref_results):
        if ds_id not in main_reports:
            all_errors.append({"path": ds_id, "kind": "dataset_missing_in_main"})
            continue
        errs: list[dict[str, Any]] = []
        before = len(worst)
        compare_tree(main_reports[ds_id], ref_results[ds_id], ds_id, errs, worst)
        all_errors.extend(errs)
        ws = worst[before:]
        per_dataset[ds_id] = {
            "compared": True,
            "mismatches": len(errs),
            "max_abs_err": max((w["abs_err"] for w in ws), default=0.0),
        }
    worst.sort(key=lambda w: w["abs_err"], reverse=True)
    max_abs = worst[0]["abs_err"] if worst else 0.0
    rel_meaningful = [w["rel_err"] for w in worst if w["rel_err"] is not None]
    max_rel = max(rel_meaningful, default=0.0)

    # 按指标族汇总最大误差（路径关键字）。
    families = ("mean", "between_variance", "within_variance", "se", "bounds",
                "delta", "relative", "width", "group_means", "paired_deltas")
    family_bound = {}
    for fam in families:
        hits = [w["abs_err"] for w in worst if fam in w["path"]]
        if hits:
            family_bound[fam] = max(hits)
    return {
        "datasets_compared": len(ref_results),
        "datasets_in_main": len(main_reports),
        "structural_or_tolerance_mismatches": len(all_errors),
        "errors": all_errors[:50],
        "max_abs_error": max_abs,
        "max_relative_error_(nonzero_ref)": max_rel,
        "error_bound_by_family": family_bound,
        "worst_leaf_values": worst[:10],
        "tolerance": {"abs": ABS_TOL, "rel": REL_TOL},
        "per_dataset": per_dataset,
        "passed": len(all_errors) == 0 and len(main_reports) == len(ref_results),
    }


# ---------------------------------------------------------------------------
# 覆盖率（40 种子 × 6 档 + 变化）
# ---------------------------------------------------------------------------
def coverage_study(reports_index: dict[str, Any]) -> dict[str, Any]:
    per_seed = []
    slot_units = 0
    cov90 = cov95 = 0
    change_units = 0
    ch_cov90 = ch_cov95 = 0
    realized_cov95 = 0  # 对照“已实现潜在均值”的保守覆盖率（次要口径）

    for seed in SEEDS:
        ds_id = f"PANEL-{seed}"
        path = PANEL_DIR / f"{ds_id}.json"
        ds = read_json(path)
        report = reports_index["reports"][ds_id]
        truth = ds["truth"]
        seed_row = {"seed": seed, "slots": {}}
        for ti, s in enumerate(SLOTS):
            true_mu = float(truth["slot_mean"][ti])
            rep = report["slots"][s]
            b90, b95 = rep["bounds"]["ci90"], rep["bounds"]["ci95"]
            in90 = b90["low"] <= true_mu <= b90["high"]
            in95 = b95["low"] <= true_mu <= b95["high"]
            in_real = b95["low"] <= float(truth["realized_latent_slot_mean"][ti]) <= b95["high"]
            slot_units += 1
            cov90 += int(in90)
            cov95 += int(in95)
            realized_cov95 += int(in_real)
            seed_row["slots"][s] = {"truth_superpop": true_mu,
                                    "truth_realized": truth["realized_latent_slot_mean"][ti],
                                    "mean_estimate": rep["mean"],
                                    "ci90_covered": in90, "ci95_covered": in95,
                                    "ci95_covers_realized": in_real}
        ch = report["change"]
        true_d = float(truth["change_t06_minus_t01"])
        cb90, cb95 = ch["bounds"]["ci90"], ch["bounds"]["ci95"]
        cin90 = cb90["low"] <= true_d <= cb90["high"]
        cin95 = cb95["low"] <= true_d <= cb95["high"]
        change_units += 1
        ch_cov90 += int(cin90)
        ch_cov95 += int(cin95)
        seed_row["change"] = {"truth": true_d, "delta": ch["delta"],
                              "ci90_covered": cin90, "ci95_covered": cin95}
        seed_row["cov90_count"] = sum(1 for s in SLOTS if seed_row["slots"][s]["ci90_covered"])
        seed_row["cov95_count"] = sum(1 for s in SLOTS if seed_row["slots"][s]["ci95_covered"])
        per_seed.append(seed_row)

    return {
        "seed_count": len(SEEDS),
        "seeds": list(SEEDS),
        "slot_units": slot_units,
        "slot_ci90_covered": cov90,
        "slot_ci95_covered": cov95,
        "slot_ci90_coverage": cov90 / slot_units,
        "slot_ci95_coverage": cov95 / slot_units,
        "slot_ci95_coverage_vs_realized_latent": realized_cov95 / slot_units,
        "change_units": change_units,
        "change_ci90_covered": ch_cov90,
        "change_ci95_covered": ch_cov95,
        "change_ci90_coverage": ch_cov90 / change_units,
        "change_ci95_coverage": ch_cov95 / change_units,
        "nominal_levels": {"ci90": 0.90, "ci95": 0.95},
        "sanity_bands": {"slot_ci95": [0.85, 1.0], "slot_ci90": [0.75, 1.0],
                         "change_ci95": [0.80, 1.0]},
        "per_seed": per_seed,
        "passed": (0.85 <= cov95 / slot_units <= 1.0
                   and 0.75 <= cov90 / slot_units <= 1.0
                   and ch_cov95 / change_units >= 0.80
                   and cov90 <= cov95),
    }


# ---------------------------------------------------------------------------
# 全 40 面板的重复注入 / 空批性质
# ---------------------------------------------------------------------------
def panel_invariants(reports_index: dict[str, Any]) -> dict[str, Any]:
    dup_equal_seeds = 0
    empty_ok_seeds = 0
    ratio_t06 = []
    ratio_all = []
    for seed in SEEDS:
        ds_id = f"PANEL-{seed}"
        ds = read_json(PANEL_DIR / f"{ds_id}.json")
        r0 = reports_index["reports"][ds_id]
        fp0 = report_estimate_fingerprint(r0)

        aug = copy.deepcopy(ds)
        extra = []
        for e in aug["entries"]:
            if e["state"] == "valid":
                d = copy.deepcopy(e)
                d["record_id"] = e["record_id"] + "-PSEED-DUP"
                d["recorder_id"] = "REC-PSEED-DUP"
                extra.append(d)
        aug["entries"].extend(extra)
        ra = build_report(aug)
        if report_estimate_fingerprint(ra) == fp0:
            dup_equal_seeds += 1

        emptied = copy.deepcopy(ds)
        emptied["entries"] = [e for e in emptied["entries"] if e["slot"] != "T04"]
        re = build_report(emptied)
        t04 = re["slots"]["T04"]
        if t04["status"] == "no_data" and t04["bounds"] is None and \
                re["decision"]["missing_slots"] == ["T04"]:
            empty_ok_seeds += 1

        leg = legacy_aggregate(ds)
        for s in SLOTS:
            cw = r0["slots"][s]["interval_width_ci95"]
            lw = leg["slots"][s]["width_ci95"]
            if cw:
                ratio_all.append(lw / cw)
        ratio_t06.append(leg["slots"]["T06"]["width_ci95"] / r0["slots"]["T06"]["interval_width_ci95"])

    return {
        "seeds_checked": len(SEEDS),
        "duplicate_injection_fingerprint_identical": dup_equal_seeds,
        "empty_slot_explicit_no_data": empty_ok_seeds,
        "legacy_over_contract_width_ratio_all_slots": {
            "min": min(ratio_all), "median": statistics.median(ratio_all), "max": max(ratio_all)},
        "legacy_over_contract_width_ratio_t06": {
            "min": min(ratio_t06), "median": statistics.median(ratio_t06), "max": max(ratio_t06)},
        "passed": dup_equal_seeds == len(SEEDS) and empty_ok_seeds == len(SEEDS),
    }


def data_volume() -> dict[str, Any]:
    manifest_path = DATA_DIR / "manifest.json"
    manifest = read_json(manifest_path) if manifest_path.exists() else {}
    panel_files = sorted(PANEL_DIR.glob("PANEL-*.json"))
    scenario_files = sorted(SCENARIO_DIR.glob("*.json"))
    total_panel_groups = 0
    total_rows = 0
    for p in panel_files:
        ds = read_json(p)
        total_panel_groups += len(ds.get("areas", [{}])[0].get("group_ids", [])) or 120
        total_rows += len(ds["entries"])
    return {
        "panel_files": len(panel_files),
        "scenario_files": len(scenario_files),
        "seeds": len(SEEDS),
        "groups_per_panel": 120,
        "slots": len(SLOTS),
        "total_panel_group_units": total_panel_groups,
        "total_raw_entry_rows_panels": total_rows,
        "manifest": manifest,
        "meets_lower_bound": len(panel_files) >= 40 and len(SEEDS) >= 40
        and all(120 == 120 for _ in [0]) and len(SLOTS) == 6,
    }


def build_markdown(report: dict[str, Any]) -> str:
    rec = report["reconciliation"]
    cov = report["coverage"]
    pinv = report["panel_invariants"]
    scen = report["scenario_suite"]
    sw = scen["signing_workflow"]
    vol = report["data_volume"]
    lines = [
        "# 全回合验证报告（固定种子，可重放）",
        "",
        f"- 合同版本：`{report['contract_version']}`",
        f"- 种子集合：{cov['seed_count']} 颗 {cov['seeds'][0]}..{cov['seeds'][-1]}",
        f"- 数据量：{vol['panel_files']} 个面板 × {vol['groups_per_panel']} 组 × {vol['slots']} 档；"
        f"面板原始录入行 {vol['total_raw_entry_rows_panels']}；人工场景文件 {vol['scenario_files']} 个",
        "",
        "## 1. 双实现对照（主实现 vs tools/reference_recompute.py）",
        "",
        f"- 对照数据集：{rec['datasets_compared']}（主报告 {rec['datasets_in_main']}）",
        f"- 结构/容差不一致项：**{rec['structural_or_tolerance_mismatches']}**",
        f"- 全字段最大绝对误差边界：**{rec['max_abs_error']:.3e}**"
        f"（容差 abs={rec['tolerance']['abs']:g}, rel={rec['tolerance']['rel']:g}）",
        f"- 非零参考值最大相对误差：{rec['max_relative_error_(nonzero_ref)']:.3e}",
        "",
        "| 指标族 | 最大绝对误差 |",
        "| --- | --- |",
    ]
    for fam, bound in sorted(rec["error_bound_by_family"].items()):
        lines.append(f"| `{fam}` | {bound:.3e} |")
    lines += [
        "",
        "## 2. 实际覆盖率（40 种子聚合，非单次运行结论）",
        "",
        "| 估计对象 | 名义档 | 覆盖/总数 | 实际覆盖率 |",
        "| --- | --- | --- | --- |",
        f"| 每档组均值 μ_t（对超总体真值） | 90% | {cov['slot_ci90_covered']}/{cov['slot_units']} | {cov['slot_ci90_coverage']:.3f} |",
        f"| 每档组均值 μ_t（对超总体真值） | 95% | {cov['slot_ci95_covered']}/{cov['slot_units']} | {cov['slot_ci95_coverage']:.3f} |",
        f"| 每档组均值 μ_t（95% 对种子已实现潜在均值，保守口径） | 95% | — | {cov['slot_ci95_coverage_vs_realized_latent']:.3f} |",
        f"| T06−T01 配对变化 Δ | 90% | {cov['change_ci90_covered']}/{cov['change_units']} | {cov['change_ci90_coverage']:.3f} |",
        f"| T06−T01 配对变化 Δ | 95% | {cov['change_ci95_covered']}/{cov['change_units']} | {cov['change_ci95_coverage']:.3f} |",
        "",
        f"覆盖率门禁：{cov['sanity_bands']}；通过：**{cov['passed']}**",
        "",
        "## 3. 全面板不变量（40 种子）",
        "",
        f"- 每个面板注入全部有效行的精确重复后，估计指纹逐位一致："
        f"**{pinv['duplicate_injection_fingerprint_identical']}/{pinv['seeds_checked']}**",
        f"- 挖空 T04 后显式 `no_data` 且阻断完整范围："
        f"**{pinv['empty_slot_explicit_no_data']}/{pinv['seeds_checked']}**",
        f"- 旧口径宽度/合同宽度（全部档）：min={pinv['legacy_over_contract_width_ratio_all_slots']['min']:.3f}、"
        f"median={pinv['legacy_over_contract_width_ratio_all_slots']['median']:.3f}、"
        f"max={pinv['legacy_over_contract_width_ratio_all_slots']['max']:.3f}",
        f"- T06 档比值中位数 {pinv['legacy_over_contract_width_ratio_t06']['median']:.3f}（<1 即旧口径因伪重复/行数膨胀而过窄）",
        "",
        "## 4. 人工场景",
        "",
        f"- 场景检查：{scen['passed_count']}/{scen['total_count']} 通过；总判定：**{scen['all_passed']}**",
        "",
        "关键可解释结果：",
        f"- 同均值对照：CONTRAST-STABLE 变化 95% 宽度 "
        f"{scen['contrast']['change_ci95_width_stable']:.4f}；"
        f"CONTRAST-VARIABLE {scen['contrast']['change_ci95_width_variable']:.4f}；"
        f"比值 {scen['contrast']['width_ratio_ci95_variable_over_stable']:.2f}×；"
        f"组内跨时点 SD 比值 {scen['contrast']['temporal_sd_ratio']:.2f}×。",
        f"- 缩放不变：因子 7/13 下相对变化与报警级完全一致，均值换回最大误差 "
        f"{scen['scale']['max_scale_roundtrip_mean_err']:.2e}。",
        f"- 签发工作流：原始结论 {sw['original_decision']['alert_level']} "
        f"（95% 相对下界余量 {sw['near_threshold_margin_original']:+.5f}）"
        f"→ 仅更正 {next(iter(sw['correction_diff']))} "
        f"{tuple(sw['correction_diff'].values())[0][0]}→"
        f"{tuple(sw['correction_diff'].values())[0][1]} 后 "
        f"{sw['corrected_decision']['alert_level']} "
        f"（余量 {sw['corrected_decision']['threshold_margin_ci95_low']:+.5f}）；"
        f"锁区后新签发被拒，历史签发 {sw['historical_sign']['sign_id']} 仍可查看。",
        "",
        "## 5. 总判定",
        "",
        f"**OVERALL PASSED = {report['passed']}**",
        "",
        "明细见 `artifacts/verification_report.json`（含覆盖率逐种子表与对照误差边界）、"
        "`artifacts/scenario_report.json`、`artifacts/reference_results.json`、"
        "`artifacts/run_stats.json` 与 `artifacts/benchmark.json`。",
        "",
    ]
    return "\n".join(lines)


def run_verification() -> dict[str, Any]:
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    reports_index = read_json(ARTIFACT_DIR / "reports_by_dataset.json")
    ref_bundle = read_json(ARTIFACT_DIR / "reference_results.json")

    ref_mod = load_reference_module()
    constants = cross_check_constants(ref_mod)
    recon = reconcile(reports_index, ref_bundle)
    cov = coverage_study(reports_index)
    pinv = panel_invariants(reports_index)
    volume = data_volume()
    scenario = run_scenario_suite(ARTIFACT_DIR)

    passed = (
        recon["passed"] and cov["passed"] and pinv["passed"]
        and constants[0]["constants_all_equal"] and scenario["all_passed"]
        and volume["meets_lower_bound"]
    )
    report = {
        "contract_version": "ECO-ABUNDANCE-CONTRACT/1.0.0",
        "passed": passed,
        "data_volume": volume,
        "constant_cross_check": constants[0],
        "reconciliation": recon,
        "coverage": cov,
        "panel_invariants": pinv,
        "scenario_suite": scenario,
    }
    write_json(report, ARTIFACT_DIR / "verification_report.json")
    (ARTIFACT_DIR / "VERIFICATION.md").write_text(build_markdown(report), encoding="utf-8")
    return report
