"""报告构建：确定性 ID、结果哈希、数据集加载与落盘。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Sequence

from .contract import CONTRACT_VERSION, REPO_ROOT, REPORT_DIR, canonical_json, sha256_obj, sha256_text, short_id
from .stats import aggregate_entries


def load_dataset(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as f:
        return json.load(f)


def dataset_sha(dataset: dict[str, Any]) -> str:
    """对数据集逻辑内容（不含文件排版）求确定性哈希。"""
    return sha256_obj(dataset)


def build_report(
    dataset: dict[str, Any],
    *,
    group_ids: Sequence[str] | None = None,
    slots: Sequence[str] | None = None,
    area_id: str | None = None,
    report_scope_name: str | None = None,
) -> dict[str, Any]:
    """从原始录入数据集构建一份汇总报告（含确定性 report_id / result_sha256）。"""
    from .contract import SLOTS

    slots = tuple(slots or SLOTS)
    ds_id = str(dataset.get("dataset_id") or dataset.get("id") or "UNKNOWN")
    ds_hash = dataset_sha(dataset)
    area = area_id or dataset.get("area_id") or (dataset.get("areas") or [{}])[0].get("area_id")

    report = aggregate_entries(
        dataset.get("entries", []),
        dataset_id=ds_id,
        dataset_sha256=ds_hash,
        area_id=area,
        group_ids=group_ids,
        slots=slots,
    )
    if report_scope_name:
        report["scope_name"] = report_scope_name

    # report_id 绑定合同 + scope + 数据版本；result_sha 绑定全部估计结果。
    identity = {
        "contract_version": CONTRACT_VERSION,
        "dataset_id": ds_id,
        "dataset_sha256": ds_hash,
        "scope": report["scope"],
        "scope_name": report.get("scope_name"),
    }
    report["report_id"] = short_id("RPT", sha256_text(canonical_json(identity)))
    result_payload = {k: v for k, v in report.items() if k not in ("report_id", "result_sha256")}
    report["result_sha256"] = sha256_obj(result_payload)
    return report


def report_estimate_fingerprint(report: dict[str, Any]) -> str:
    """只对估计结论（各档统计 + 变化 + 判定）求哈希，用于范围隔离/更正对比。"""
    payload = {
        "slots": {
            s: {k: v for k, v in r.items() if k in (
                "status", "group_count", "mean", "between_variance", "within_variance",
                "se", "bounds", "interval_width_ci95", "group_means")}
            for s, r in report["slots"].items()
        },
        "change": report["change"],
        "decision": report["decision"],
    }
    return sha256_obj(payload)


def write_report(report: dict[str, Any], out_dir: str | Path = REPORT_DIR) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{report['report_id']}.json"
    with path.open("w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    return path


def write_json(obj: Any, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    return path


def read_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as f:
        return json.load(f)
