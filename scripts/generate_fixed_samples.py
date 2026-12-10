#!/usr/bin/env python3
"""固定样本脚本：用 40 颗可重跑种子生成百组×六档面板，并写出人工场景资料与清单。

用法：python3 scripts/generate_fixed_samples.py
输出：data/samples/panels/PANEL-<seed>.json、data/samples/scenarios/*.json、
      data/samples/manifest.json（含每文件行数/哈希与种子集合）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from eco_abundance.contract import DATA_DIR, PANEL_DIR, SCENARIO_DIR, SEEDS  # noqa: E402
from eco_abundance.generator import generate_panel  # noqa: E402
from eco_abundance.scenarios import write_scenario_samples  # noqa: E402
from eco_abundance.reports import sha256_text, canonical_json  # noqa: E402


def _file_sha(path: Path) -> str:
    return sha256_text(path.read_text(encoding="utf-8"))


def generate_all() -> dict:
    PANEL_DIR.mkdir(parents=True, exist_ok=True)
    SCENARIO_DIR.mkdir(parents=True, exist_ok=True)

    # 清理旧面板，保证种子集合变化后无残留。
    for old in PANEL_DIR.glob("PANEL-*.json"):
        old.unlink()

    manifest_files = []
    seed_summaries = []
    total_rows = 0
    for seed in SEEDS:
        ds = generate_panel(seed)
        path = PANEL_DIR / f"{ds['dataset_id']}.json"
        with path.open("w", encoding="utf-8") as f:
            json.dump(ds, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
        total_rows += len(ds["entries"])
        ga = ds["generation_audit"]
        seed_summaries.append({
            "seed": seed,
            "dataset_id": ds["dataset_id"],
            "groups": len(ds["areas"][0]["group_ids"]),
            "slots": len(ds["slots"]),
            "raw_rows": ga["raw_rows"],
            "canonical_observations": ga["canonical_observations"],
            "exact_duplicate_collapsed": ga["exact_duplicate_collapsed"],
            "superseded_excluded": ga["superseded_excluded"],
            "void_excluded": ga["void_excluded"],
            "anomaly_groups": ds["truth"]["anomaly_group_ids"],
            "file_sha256": _file_sha(path),
        })
        manifest_files.append({"path": str(path.relative_to(REPO_ROOT)),
                               "kind": "panel", "dataset_id": ds["dataset_id"],
                               "sha256": _file_sha(path)})

    scenario_paths = write_scenario_samples(SCENARIO_DIR)
    for p in scenario_paths:
        manifest_files.append({"path": str(p.relative_to(REPO_ROOT)),
                               "kind": "scenario",
                               "dataset_id": p.stem, "sha256": _file_sha(p)})

    manifest = {
        "contract_version": "ECO-ABUNDANCE-CONTRACT/1.0.0",
        "seed_set": list(SEEDS),
        "seed_count": len(SEEDS),
        "groups_per_panel": 120,
        "slots": ["T01", "T02", "T03", "T04", "T05", "T06"],
        "total_panel_raw_rows": total_rows,
        "panel_seeds": seed_summaries,
        "files": manifest_files,
        "replay": "python3 scripts/generate_fixed_samples.py  # 同种子+同代码 → 同文件哈希",
    }
    with (DATA_DIR / "manifest.json").open("w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")
    print(f"generated {len(SEEDS)} panels ({total_rows} raw rows) + "
          f"{len(scenario_paths)} scenario datasets -> {DATA_DIR.relative_to(REPO_ROOT)}")
    return manifest


def main() -> int:
    generate_all()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
