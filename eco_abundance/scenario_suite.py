"""人工场景校验套件：把任务要求的可解释对照、不变量、边界、隔离与签发工作流
全部跑一遍，产出 artifacts/scenario_report.json。

每个检查独立捕获异常，最终 all_passed 供 verification/run_all 作为门禁。
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Callable

from . import scenarios as SCN
from .contract import (
    ARTIFACT_DIR,
    CONTRACT_VERSION,
    SIGN_DATE,
    SIGNING_DIR,
    Z95,
)
from .model import resolve_observations
from .reports import build_report, report_estimate_fingerprint, write_report, write_json
from .signing import SigningAuthority, SigningBlocked, SigningRejected, SigningRequest

TOL = 1e-9


def _close(a: float, b: float, rel: float = 1e-10, abs_tol: float = 1e-9) -> bool:
    return math.isclose(float(a), float(b), rel_tol=rel, abs_tol=abs_tol)


class CheckRecorder:
    def __init__(self) -> None:
        self.checks: list[dict[str, Any]] = []

    def run(self, cid: str, title: str, fn: Callable[[], dict[str, Any] | None]) -> bool:
        try:
            detail = fn() or {}
            passed = bool(detail.pop("passed", True))
            self.checks.append({"check_id": cid, "title": title, "passed": passed, **detail})
            return passed
        except Exception as exc:  # noqa: BLE001 - 套件需要记录而非中断
            self.checks.append({"check_id": cid, "title": title, "passed": False,
                                "error": f"{type(exc).__name__}: {exc}"})
            return False

    @property
    def all_passed(self) -> bool:
        return all(c["passed"] for c in self.checks)


def _width(report: dict[str, Any], slot: str, tier: str = "ci95") -> float:
    return report["slots"][slot]["bounds"][tier]["high"] - report["slots"][slot]["bounds"][tier]["low"]


def _change_width(report: dict[str, Any], tier: str = "ci95") -> float:
    b = report["change"]["bounds"][tier]
    return b["high"] - b["low"]


def run_contrast(rec: CheckRecorder, out: dict[str, Any]) -> None:
    a = SCN.contrast_dataset("STABLE")
    b = SCN.contrast_dataset("VARIABLE")
    ra = build_report(a)
    rb = build_report(b)

    def check() -> dict[str, Any]:
        slot_means_a = {s: ra["slots"][s]["mean"] for s in SCN.SLOTS}
        slot_means_b = {s: rb["slots"][s]["mean"] for s in SCN.SLOTS}
        same_mean = all(_close(slot_means_a[s], 17.0) and _close(slot_means_b[s], 17.0)
                        for s in SCN.SLOTS)
        w90a, w95a = _change_width(ra, "ci90"), _change_width(ra, "ci95")
        w90b, w95b = _change_width(rb, "ci90"), _change_width(rb, "ci95")
        ratio95 = w95b / w95a
        ratio90 = w90b / w90a
        ts_a = ra["change"]["temporal_within_sd"]
        ts_b = rb["change"]["temporal_within_sd"]
        ts_ratio = ts_b / ts_a
        delta_a, delta_b = ra["change"]["delta"], rb["change"]["delta"]
        passed = (
            same_mean
            and w95b > 3.0 * w95a
            and w90b > 3.0 * w90a
            and ts_b > 3.0 * ts_a
            and _close(delta_a, 0.0, abs_tol=1e-9)
            and _close(delta_b, 0.0, abs_tol=1e-9)
        )
        out["contrast"] = {
            "passed": passed,
            "slot_means_stable": slot_means_a,
            "slot_means_variable": slot_means_b,
            "change_delta_stable": delta_a,
            "change_delta_variable": delta_b,
            "change_ci95_width_stable": w95a,
            "change_ci95_width_variable": w95b,
            "change_ci90_width_stable": w90a,
            "change_ci90_width_variable": w90b,
            "width_ratio_ci95_variable_over_stable": ratio95,
            "width_ratio_ci90_variable_over_stable": ratio90,
            "temporal_within_sd_stable": ts_a,
            "temporal_within_sd_variable": ts_b,
            "temporal_sd_ratio": ts_ratio,
            "explanation": (
                "两资料每一档的整数计数均值都精确为 17（同均值）；STABLE 的群组水平跨时点"
                "基本固定，T01→T06 配对差仅由 ±1 抖动构成（+1×16 组、−2×8 组），配对变化"
                "标准误小；VARIABLE 保持每档同一组水平多重集，但组水平随时点置换轮转，"
                "T01→T06 配对差为 +8×12 组、−8×12 组，组内（跨时点）离散约为 STABLE 的"
                f"{ts_ratio:.1f} 倍，故变化的 95% 边界宽度约为 {ratio95:.1f} 倍——区间区别"
                "完全由可核算的组内变化结构解释，而非样本量或均值差异。"
            ),
        }
        return {"passed": passed, "measurements": out["contrast"]}

    rec.run("CONTRAST-01", "同均值、不同组内变化 → 可解释的区间区别", check)


def run_scale(rec: CheckRecorder, out: dict[str, Any]) -> None:
    base = SCN.signing_case_v1()
    factors = (7, 13)
    rb0 = build_report(base)
    results = []
    all_ok = True
    max_roundtrip_err = 0.0
    max_metric_rel_err = 0.0
    for k in factors:
        scaled = SCN.scale_dataset(base, k)
        rk = build_report(scaled)
        per_slot = []
        for s in SCN.SLOTS:
            a0, ak = rb0["slots"][s], rk["slots"][s]
            if a0["status"] in ("ok", "single_group"):
                errs = {
                    "mean": abs(ak["mean"] - k * a0["mean"]),
                    "se": abs(ak["se"] - k * a0["se"]),
                    "ci95_low": abs(ak["bounds"]["ci95"]["low"] - k * a0["bounds"]["ci95"]["low"]),
                    "ci95_high": abs(ak["bounds"]["ci95"]["high"] - k * a0["bounds"]["ci95"]["high"]),
                }
                if a0["between_variance"] is not None:
                    errs["between_variance"] = abs(ak["between_variance"] - k * k * a0["between_variance"])
                row_ok = all(v < 1e-6 for v in errs.values())
                all_ok &= row_ok
                per_slot.append({"slot": s, "max_abs_err": max(errs.values())})
                max_roundtrip_err = max(max_roundtrip_err, abs(ak["mean"] / k - a0["mean"]))
        c0, ck = rb0["change"], rk["change"]
        rel_err = abs(ck["relative_delta"] - c0["relative_delta"])
        z0 = c0["delta"] / c0["se_delta"]
        zk = ck["delta"] / ck["se_delta"]
        z_err = abs(zk - z0) / max(1.0, abs(z0))
        alert_equal = rb0["decision"]["alert_level"] == rk["decision"]["alert_level"]
        upd_equal = rb0["decision"]["recommend_update"] == rk["decision"]["recommend_update"]
        margin_err = abs(rk["decision"]["threshold_margin_ci95_low"]
                         - rb0["decision"]["threshold_margin_ci95_low"])
        scale_ok = rel_err < 1e-12 and z_err < 1e-10 and alert_equal and upd_equal and margin_err < 1e-12
        all_ok &= scale_ok
        max_metric_rel_err = max(max_metric_rel_err, rel_err, z_err)
        results.append({
            "factor": k,
            "relative_delta_base": c0["relative_delta"],
            "relative_delta_scaled": ck["relative_delta"],
            "relative_delta_abs_err": rel_err,
            "z_delta_over_se_base": z0,
            "z_delta_over_se_scaled": zk,
            "z_relative_err": z_err,
            "alert_base": rb0["decision"]["alert_level"],
            "alert_scaled": rk["decision"]["alert_level"],
            "recommend_base": rb0["decision"]["recommend_update"],
            "recommend_scaled": rk["decision"]["recommend_update"],
            "relative_margin_abs_err": margin_err,
            "slot_checks": per_slot,
            "scale_invariant": scale_ok,
        })
    passed = all_ok and max_roundtrip_err < 1e-10
    out["scale"] = {"passed": passed, "max_scale_roundtrip_mean_err": max_roundtrip_err,
                    "max_relative_metric_err": max_metric_rel_err, "factors": results,
                    "known_factor_note": "缩放因子为合同场景固定的 7 与 13；相对尺度=缩放估计/因子。"}
    rec.run("SCALE-01", "整体单位按已知因子缩放：换回相对尺度与报警级一致",
            lambda: {"passed": passed, **out["scale"]})


def run_invariants(rec: CheckRecorder, out: dict[str, Any]) -> None:
    clean = SCN.invariant_clean()
    dup = SCN.invariant_duplicates()
    r_clean = build_report(clean)
    r_dup = build_report(dup)
    fp_clean = report_estimate_fingerprint(r_clean)
    fp_dup = report_estimate_fingerprint(r_dup)

    # 单条观测重复注入
    one_dup = copy.deepcopy(clean)
    row = next(e for e in one_dup["entries"] if e["observation_id"] == "O-INV-IV03-T02")
    one_dup["entries"].append({
        "record_id": "R-INV-IV03-T02-DUP-X", "observation_id": row["observation_id"],
        "group_id": row["group_id"], "slot": row["slot"], "visit_seq": row["visit_seq"],
        "count": row["count"], "recorder_id": "REC-I9", "version": 1, "state": "valid",
        "uploaded_at": "2026-02-09T09:09:00Z",
    })
    r_one_dup = build_report(one_dup)
    fp_one_dup = report_estimate_fingerprint(r_one_dup)

    dup_exact_equal = fp_clean == fp_dup and fp_clean == fp_one_dup
    width_exact = all(
        r_clean["slots"][s]["bounds"]["ci95"]["half_width"]
        == r_dup["slots"][s]["bounds"]["ci95"]["half_width"]
        for s in SCN.SLOTS
    )

    empty_omit = build_report(SCN.invariant_empty_omit())
    empty_void = build_report(SCN.invariant_empty_void())

    def empty_ok(r: dict[str, Any]) -> bool:
        t04 = r["slots"]["T04"]
        return (t04["status"] == "no_data" and t04["mean"] is None and t04["bounds"] is None
                and t04["interval_width_ci95"] is None
                and not r["decision"]["scope_complete"]
                and r["decision"]["missing_slots"] == ["T04"]
                and r["decision"]["alert_level"] == "insufficient_data")

    empty_omit_ok = empty_ok(empty_omit)
    empty_void_ok = empty_ok(empty_void)

    # 旧口径对照：重复资料上旧实现因行数膨胀而把区间压到约 1/sqrt(2)。
    from .legacy import legacy_aggregate
    leg_clean = legacy_aggregate(clean)
    leg_dup = legacy_aggregate(dup)
    contract_w = {s: r_clean["slots"][s]["interval_width_ci95"] for s in SCN.SLOTS}
    legacy_ratio = {}
    for s in SCN.SLOTS:
        lw = leg_dup["slots"][s]["width_ci95"]
        cw = r_dup["slots"][s]["interval_width_ci95"]
        legacy_ratio[s] = (lw / cw) if cw else None
    t04_legacy = leg_clean["slots"]["T04"]  # CLEAN 的 T04 非空；空批用 empty 数据集
    leg_empty = legacy_aggregate(SCN.invariant_empty_omit())["slots"]["T04"]

    passed = (dup_exact_equal and width_exact and empty_omit_ok and empty_void_ok
              and 0.6 < legacy_ratio["T01"] < 0.8)
    out["invariants"] = {
        "passed": passed,
        "fingerprint_clean": fp_clean,
        "fingerprint_duplicate_all": fp_dup,
        "fingerprint_duplicate_single": fp_one_dup,
        "exact_fingerprint_equal_after_duplicates": dup_exact_equal,
        "ci_half_widths_bit_equal": width_exact,
        "audit_clean": r_clean["audit"],
        "audit_duplicate": r_dup["audit"],
        "empty_omit_t04_status": empty_omit["slots"]["T04"]["status"],
        "empty_void_t04_status": empty_void["slots"]["T04"]["status"],
        "empty_omit_ok": empty_omit_ok,
        "empty_void_ok": empty_void_ok,
        "legacy_vs_contract_width_ratio_dup": legacy_ratio,
        "legacy_empty_batch": leg_empty,
        "note": "INV-DUP 每条观测多一条精确重复，旧口径 n 翻倍、宽度约为合同的 1/sqrt(2)；"
                "合同口径去重后指纹逐位不变。空批旧口径输出 [0,0] 零宽，合同输出 no_data/null。",
    }
    rec.run("INV-01", "精确重复计数不缩小边界（指纹逐位一致）",
            lambda: {"passed": dup_exact_equal and width_exact, **out["invariants"]})
    rec.run("INV-02", "空批不产生有限窄区间且阻断完整范围",
            lambda: {"passed": empty_omit_ok and empty_void_ok, **out["invariants"]})
    rec.run("INV-03", "旧口径伪重复/空批缺陷量化对照",
            lambda: {"passed": 0.6 < legacy_ratio["T01"] < 0.8 and leg_empty["width_ci95"] == 0.0,
                     **out["invariants"]})


def run_edge(rec: CheckRecorder, out: dict[str, Any], authority_edge: SigningAuthority) -> None:
    solo = build_report(SCN.edge_single_group())
    solo_ok = all(
        solo["slots"][s]["status"] == "single_group"
        and solo["slots"][s]["bounds"] is not None
        and solo["slots"][s]["interval_width_ci95"] >= 2 * Z95 * 1.0 - 1e-9
        and solo["slots"][s]["bound_basis"] == "conservative_single_group_floor"
        for s in SCN.SLOTS
    )
    change_solo_ok = solo["change"]["status"] == "single_group" and _close(
        solo["change"]["se_delta"], math.sqrt(2.0))
    nodata = build_report(SCN.edge_no_data())
    allvoid = build_report(SCN.edge_all_void())
    nodata_ok = all(nodata["slots"][s]["status"] == "no_data" for s in SCN.SLOTS)
    allvoid_ok = all(allvoid["slots"][s]["status"] == "no_data" for s in SCN.SLOTS)
    decision_block = nodata["decision"]["alert_level"] == "insufficient_data"
    reject_msg = None
    try:
        authority_edge.set_maintainable("PA-EDGE", SIGN_DATE, True)
        authority_edge.sign(SigningRequest("EDGE-REQ-001", "PA-EDGE", SIGN_DATE,
                                           nodata["report_id"]), nodata)
    except SigningRejected as exc:
        reject_msg = str(exc)
    except Exception as exc:  # noqa: BLE001
        reject_msg = f"WRONG_EXCEPTION {type(exc).__name__}: {exc}"
    signing_rejected = reject_msg is not None and "scope_incomplete" in reject_msg or (
        reject_msg is not None and "范围不完整" in reject_msg)

    passed = solo_ok and change_solo_ok and nodata_ok and allvoid_ok and decision_block and signing_rejected
    out["edge"] = {
        "passed": passed,
        "single_group_slot_status": {s: solo["slots"][s]["status"] for s in SCN.SLOTS},
        "single_group_t01_mean": solo["slots"]["T01"]["mean"],
        "single_group_t01_ci95_width": solo["slots"]["T01"]["interval_width_ci95"],
        "single_group_change_status": solo["change"]["status"],
        "single_group_change_se": solo["change"]["se_delta"],
        "no_data_status": {s: nodata["slots"][s]["status"] for s in SCN.SLOTS},
        "all_void_status": {s: allvoid["slots"][s]["status"] for s in SCN.SLOTS},
        "no_data_decision": nodata["decision"],
        "no_data_signing_rejection": reject_msg,
    }
    rec.run("EDGE-01", "只有一组：显式 single_group 与保守非退化边界",
            lambda: {"passed": solo_ok and change_solo_ok, **out["edge"]})
    rec.run("EDGE-02", "完全无数据/全作废：显式 no_data 且签发被拒",
            lambda: {"passed": nodata_ok and allvoid_ok and decision_block and signing_rejected,
                     **out["edge"]})


def run_isolation(rec: CheckRecorder, out: dict[str, Any]) -> None:
    d1 = SCN.isolation_v1()
    d2 = SCN.isolation_v2()
    r1 = build_report(d1)
    r2 = build_report(d2)
    fp1, fp2 = report_estimate_fingerprint(r1), report_estimate_fingerprint(r2)

    excluded = [f"IS{i:02d}" for i in range(1, 11) if i != 7]
    re1 = build_report(d1, group_ids=excluded)
    re2 = build_report(d2, group_ids=excluded)
    fp_ex1, fp_ex2 = report_estimate_fingerprint(re1), report_estimate_fingerprint(re2)

    only7_1 = build_report(d1, group_ids=["IS07"])
    only7_2 = build_report(d2, group_ids=["IS07"])
    fp7_1, fp7_2 = report_estimate_fingerprint(only7_1), report_estimate_fingerprint(only7_2)

    is07_t03_v1 = r1["slots"]["T03"]["group_means"]["IS07"]
    is07_t03_v2 = r2["slots"]["T03"]["group_means"]["IS07"]

    # 冻结一份 v1 历史签发（独立归档根，可查看且不被新观测回写）。
    auth_iso = SigningAuthority(root=ARTIFACT_DIR / "signing_isolation", reset=True)
    auth_iso.set_maintainable("PA-ISO", SIGN_DATE, True)
    req = SigningRequest("ISO-SIGN-001", "PA-ISO", SIGN_DATE, r1["report_id"],
                         note="隔离范围全部 10 组的历史签发")
    signed_iso = auth_iso.sign(req, r1)
    viewed = auth_iso.view_signed(signed_iso["sign_id"])
    seal_ok = SigningAuthority.verify_seal(viewed)
    archive_file = auth_iso.archive_path(signed_iso["sign_id"])
    archive_sha_before = hashlib.sha256(archive_file.read_bytes()).hexdigest()
    # 应用新观测并重算 v2（不触碰归档）。
    _ = build_report(d2)
    archive_sha_after = hashlib.sha256(archive_file.read_bytes()).hexdigest()

    passed = (
        fp1 != fp2 and fp_ex1 == fp_ex2 and fp7_1 != fp7_2
        and _close(is07_t03_v1, 12.0) and _close(is07_t03_v2, 15.0)
        and signed_iso["report_result_sha256"] == r1["result_sha256"]
        and signed_iso["report_result_sha256"] != r2["result_sha256"]
        and seal_ok and archive_sha_before == archive_sha_after
    )
    out["isolation"] = {
        "passed": passed,
        "fingerprint_all_v1": fp1,
        "fingerprint_all_v2": fp2,
        "all_scope_changed": fp1 != fp2,
        "fingerprint_excluding_is07_v1": fp_ex1,
        "fingerprint_excluding_is07_v2": fp_ex2,
        "out_of_scope_unchanged": fp_ex1 == fp_ex2,
        "fingerprint_only_is07_v1": fp7_1,
        "fingerprint_only_is07_v2": fp7_2,
        "is07_t03_group_mean_v1": is07_t03_v1,
        "is07_t03_group_mean_v2": is07_t03_v2,
        "historical_sign_id": signed_iso["sign_id"],
        "historical_seal_valid": seal_ok,
        "archive_file_sha_before_after_equal": archive_sha_before == archive_sha_after,
    }
    rec.run("ISO-01", "新补观测只影响包含该组的报告；范围外报告与历史签发不变",
            lambda: {"passed": passed, **out["isolation"]})


def run_signing_workflow(rec: CheckRecorder, out: dict[str, Any]) -> None:
    auth = SigningAuthority(root=SIGNING_DIR, reset=True)
    maintain_state_1 = auth.set_maintainable("PA-SIGN", SIGN_DATE, True)

    ds1 = SCN.signing_case_v1()
    ds2 = SCN.signing_case_v2()
    r1 = build_report(ds1)
    r2 = build_report(ds2)
    write_report(r1)
    write_report(r2)

    # 更正前后规范计数差异必须恰好一个 (group,slot)。
    c1, _ = resolve_observations(ds1["entries"])
    c2, _ = resolve_observations(ds2["entries"])
    map1 = {(o.group_id, o.slot): o.count for o in c1}
    map2 = {(o.group_id, o.slot): o.count for o in c2}
    diffs = {k: (map1[k], map2.get(k)) for k in map1 if map1[k] != map2.get(k)}

    m1 = r1["decision"]["threshold_margin_ci95_low"]
    m2 = r2["decision"]["threshold_margin_ci95_low"]
    near_threshold = 0.0 < m1 < 0.01
    flip = (r1["decision"]["alert_level"] == "action"
            and r1["decision"]["recommend_update"] is True
            and r2["decision"]["alert_level"] == "watch"
            and r2["decision"]["recommend_update"] is False
            and m2 < 0.0)
    target_key = (SCN.SIGN_CORRECTION_GROUP_ID, SCN.SIGN_CORRECTION_SLOT)
    expected_diff = {target_key: (SCN.SIGN_WRONG_COUNT, SCN.SIGN_CORRECTED_COUNT)}
    only_one_count = diffs == expected_diff
    obs_target = f"O-SIGN-{target_key[0]}-{target_key[1]}"
    version_chain = [e for e in ds2["entries"] if e["observation_id"] == obs_target]

    slot_mean_diffs = []
    for s in SCN.SLOTS:
        for g in r1["slots"][s]["group_means"]:
            v1 = r1["slots"][s]["group_means"][g]
            v2 = r2["slots"][s]["group_means"].get(g)
            if v2 is not None and not _close(v1, v2):
                slot_mean_diffs.append({"slot": s, "group_id": g, "before": v1, "after": v2})

    # 第一桩请求：原始边缘 action 报告在区域可维护当日签发（历史件）。
    req1 = SigningRequest("SIGN-REQ-001", "PA-SIGN", SIGN_DATE, r1["report_id"],
                          note="近阈值结论的签发请求（更正前录入）")
    signed1 = auth.sign(req1, r1)
    hist_view = auth.view_signed(signed1["sign_id"])
    hist_seal_ok = SigningAuthority.verify_seal(hist_view)
    archive_path = auth.archive_path(signed1["sign_id"])
    archive_sha_1 = hashlib.sha256(archive_path.read_bytes()).hexdigest()

    # 更正后的结果被维持（保留为当前报告），但结论已不满足更新签发条件。
    maintained_report_id = r2["report_id"]
    req2 = SigningRequest("SIGN-REQ-002-CORRECTED", "PA-SIGN", SIGN_DATE, r2["report_id"],
                           note="单一计数更正后的维持结果")
    corrected_rejection = None
    try:
        auth.sign(req2, r2)
    except SigningRejected as exc:
        corrected_rejection = f"{type(exc).__name__}: {exc}"
    except Exception as exc:  # noqa: BLE001
        corrected_rejection = f"WRONG_EXCEPTION {type(exc).__name__}: {exc}"

    # 仅把区域设为不可维护（数据/估计不动；重算 r2 哈希一致）。
    maintain_state_2 = auth.set_maintainable("PA-SIGN", SIGN_DATE, False)
    r2_rebuilt = build_report(SCN.signing_case_v2())
    r2_hash_stable = r2_rebuilt["result_sha256"] == r2["result_sha256"]

    # 锁区后的新请求（针对仍为 action 的历史报告身份）被当日维护闸门拒绝。
    req3 = SigningRequest("SIGN-REQ-003-AFTER-LOCK", "PA-SIGN", SIGN_DATE, r1["report_id"],
                          note="区域不可维护后的新签发请求")
    blocked_msg = None
    try:
        auth.sign(req3, r1)
    except SigningBlocked as exc:
        blocked_msg = f"{type(exc).__name__}: {exc}"
    except Exception as exc:  # noqa: BLE001
        blocked_msg = f"WRONG_EXCEPTION {type(exc).__name__}: {exc}"

    archive_sha_2 = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    signed_list = auth.list_signed()
    ledger = auth.ledger_events()
    blocked_events = [e for e in ledger if e.get("event") == "sign_blocked"]
    issued_events = [e for e in ledger if e.get("event") == "sign_issued"]
    history_still_viewable = auth.view_signed(signed1["sign_id"])["sign_id"] == signed1["sign_id"]

    passed = (
        near_threshold and flip and only_one_count
        and len(slot_mean_diffs) == 1
        and slot_mean_diffs[0]["group_id"] == target_key[0]
        and slot_mean_diffs[0]["slot"] == target_key[1]
        and signed1["status"] == "issued" and hist_seal_ok
        and corrected_rejection is not None and "未越过更新阈值" in corrected_rejection
        and maintain_state_2["maintainable"] is False
        and r2_hash_stable
        and blocked_msg is not None and "SigningBlocked" in blocked_msg
        and len(signed_list) == 1 and len(issued_events) == 1 and len(blocked_events) == 1
        and archive_sha_1 == archive_sha_2 and history_still_viewable
        and len(version_chain) == 2
        and any(e["state"] == "superseded" and e["version"] == 1 for e in version_chain)
        and any(e["state"] == "valid" and e["version"] == 2
                and e["count"] == SCN.SIGN_CORRECTED_COUNT for e in version_chain)
    )

    out["signing_workflow"] = {
        "passed": passed,
        "area": "PA-SIGN",
        "date": SIGN_DATE,
        "original_report_id": r1["report_id"],
        "corrected_report_id": maintained_report_id,
        "correction_diff": {f"{k[0]}:{k[1]}": v for k, v in diffs.items()},
        "slot_group_mean_diffs": slot_mean_diffs,
        "version_chain": [{"record_id": e["record_id"], "version": e["version"],
                           "state": e["state"], "count": e["count"]} for e in version_chain],
        "original_decision": {
            "alert_level": r1["decision"]["alert_level"],
            "recommend_update": r1["decision"]["recommend_update"],
            "relative_change": r1["decision"]["relative_change"],
            "relative_ci95_low": r1["decision"]["relative_ci95_low"],
            "threshold_margin_ci95_low": m1,
            "delta": r1["change"]["delta"],
            "se_delta": r1["change"]["se_delta"],
            "ci95": r1["change"]["bounds"]["ci95"],
        },
        "corrected_decision": {
            "alert_level": r2["decision"]["alert_level"],
            "recommend_update": r2["decision"]["recommend_update"],
            "relative_change": r2["decision"]["relative_change"],
            "relative_ci95_low": r2["decision"]["relative_ci95_low"],
            "threshold_margin_ci95_low": m2,
            "delta": r2["change"]["delta"],
            "se_delta": r2["change"]["se_delta"],
            "ci95": r2["change"]["bounds"]["ci95"],
        },
        "near_threshold_margin_original": m1,
        "flip_occurred": flip,
        "maintainable_before": maintain_state_1["maintainable"],
        "maintainable_after": maintain_state_2["maintainable"],
        "historical_sign": {"sign_id": signed1["sign_id"], "seal": signed1["seal"],
                            "report_result_sha256": signed1["report_result_sha256"],
                            "seal_valid": hist_seal_ok,
                            "archive_file_sha": archive_sha_1},
        "corrected_request_outcome": corrected_rejection,
        "locked_new_request_outcome": blocked_msg,
        "archive_count_after_lock": len(signed_list),
        "ledger_issued_count": len(issued_events),
        "ledger_blocked_count": len(blocked_events),
        "history_viewable_after_lock": history_still_viewable,
        "archive_bytes_unchanged": archive_sha_1 == archive_sha_2,
        "corrected_report_hash_stable_on_recompute": r2_hash_stable,
        "transcript": [
            "1. 签发方消费 SIGN-CASE-V1 完整六档范围与估计：action，95% 相对下界距阈值仅 "
            f"{m1:+.6f}（相对尺度），属接近阈值的可更新结论。",
            "2. 当日 PA-SIGN 可维护=True，SIGN-REQ-001 签发历史件 "
            f"{signed1['sign_id']} 并归档、上台账。",
            "3. 仅更正 "
            f"{target_key[0]}/{target_key[1]} 一个有效群组计数 "
            f"{SCN.SIGN_WRONG_COUNT}→{SCN.SIGN_CORRECTED_COUNT}"
            "（旧 v1 superseded，新 v2 valid）；"
            "重算后唯一变化的组摘要即该格，结论翻转为 watch（95% 相对下界 "
            f"{m2:+.6f}），更正结果被维持为当前报告 {maintained_report_id}。",
            "4. 更正后的请求因不再满足更新阈值被拒（不产生签发）。",
            "5. 仅将 PA-SIGN 当日状态置为不可维护（计数与估计不变，重算哈希一致）。",
            "6. 锁后新签发请求 SIGN-REQ-003 被 SigningBlocked 拒绝并记 sign_blocked；"
            f"归档仍只有 {len(signed_list)} 份历史签发，{signed1['sign_id']} 随时可查看且封印有效、字节未变。",
        ],
    }
    rec.run("SIGN-01", "单组计数更正翻转近阈值结论并维持结果",
            lambda: {"passed": near_threshold and flip and only_one_count
                     and len(slot_mean_diffs) == 1, **out["signing_workflow"]})
    rec.run("SIGN-02", "区域不可维护后历史可查看、不产生新签发",
            lambda: {"passed": passed, **out["signing_workflow"]})


def run_scenario_suite(artifacts_dir: Path | str = ARTIFACT_DIR) -> dict[str, Any]:
    artifacts_dir = Path(artifacts_dir)
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    rec = CheckRecorder()
    out: dict[str, Any] = {"contract_version": CONTRACT_VERSION, "suite": "hand_scenarios"}

    edge_auth = SigningAuthority(root=artifacts_dir / "signing_edge", reset=True)

    runners = [
        ("contrast", lambda: run_contrast(rec, out)),
        ("scale", lambda: run_scale(rec, out)),
        ("invariants", lambda: run_invariants(rec, out)),
        ("edge", lambda: run_edge(rec, out, edge_auth)),
        ("isolation", lambda: run_isolation(rec, out)),
        ("signing_workflow", lambda: run_signing_workflow(rec, out)),
    ]
    for name, runner in runners:
        try:
            runner()
        except Exception as exc:  # noqa: BLE001 - 记录为失败检查并继续其余场景
            rec.checks.append({"check_id": f"SUITE-RUNNER-{name.upper()}",
                               "title": f"场景运行器 {name} 异常中断",
                               "passed": False,
                               "error": f"{type(exc).__name__}: {exc}"})

    out["checks"] = rec.checks
    out["all_passed"] = rec.all_passed
    out["passed_count"] = sum(1 for c in rec.checks if c["passed"])
    out["total_count"] = len(rec.checks)
    write_json(out, artifacts_dir / "scenario_report.json")
    return out
