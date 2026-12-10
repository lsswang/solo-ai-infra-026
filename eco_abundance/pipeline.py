"""批量管线：遍历 data/samples 下全部固定样本，构建报告并写产物。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .contract import ARTIFACT_DIR, DATA_DIR, REPORT_DIR
from .reports import build_report, write_json, write_report


def run_pipeline(samples_dir: str | Path = DATA_DIR,
                 out_dir: str | Path = REPORT_DIR) -> dict[str, Any]:
    samples_dir = Path(samples_dir)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("RPT-*.json"):
        old.unlink()

    by_dataset: dict[str, Any] = {}
    files = sorted(
        list((samples_dir / "panels").glob("*.json"))
        + list((samples_dir / "scenarios").glob("*.json"))
    )
    files = [p for p in files if p.is_file() and p.name != "manifest.json"]
    for path in files:
        with path.open("r", encoding="utf-8") as f:
            dataset = json.load(f)
        ds_id = str(dataset.get("dataset_id") or dataset.get("id") or path.stem)
        report = build_report(dataset)
        write_report(report, out_dir)
        by_dataset[ds_id] = report

    index_path = ARTIFACT_DIR / "reports_by_dataset.json"
    write_json({"contract_version": by_dataset and next(iter(by_dataset.values()))["contract_version"],
                "dataset_count": len(by_dataset),
                "reports": by_dataset}, index_path)
    return {"dataset_count": len(by_dataset), "report_dir": str(out_dir),
            "index_path": str(index_path)}
