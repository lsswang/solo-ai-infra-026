#!/usr/bin/env python3
"""整回合入口：生成固定样本 → 主管线汇总 → 独立参照重算 → 总验证（含场景）→ 单元测试。

单进程完成全部阶段（参照实现以独立模块加载，统计代码不共享），并记录
分阶段耗时与常驻内存峰值到 artifacts/run_stats.json。

用法：python3 scripts/run_all.py [--skip-tests]
"""
from __future__ import annotations

import importlib.util
import json
import resource
import sys
import threading
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from eco_abundance.contract import ARTIFACT_DIR  # noqa: E402


def read_vm_rss_kb() -> int:
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except OSError:
        return 0
    return 0


class RssSampler:
    def __init__(self, interval: float = 0.01) -> None:
        self.interval = interval
        self.peak_kb = read_vm_rss_kb()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.peak_kb = max(self.peak_kb, read_vm_rss_kb())
            self._stop.wait(self.interval)

    def start(self) -> "RssSampler":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()


def run_reference_stage() -> int:
    ref_path = REPO_ROOT / "tools" / "reference_recompute.py"
    spec = importlib.util.spec_from_file_location("reference_recompute_oracle_run", ref_path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return int(mod.main())


def run_unit_tests() -> dict:
    loader = unittest.TestLoader()
    suite = loader.discover(str(REPO_ROOT / "tests"), top_level_dir=str(REPO_ROOT))
    runner = unittest.TextTestRunner(verbosity=1)
    result = runner.run(suite)
    return {
        "tests_run": result.testsRun,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "skipped": len(result.skipped),
        "successful": result.wasSuccessful(),
    }


def main(argv: list[str] | None = None) -> int:
    argv = argv or sys.argv[1:]
    skip_tests = "--skip-tests" in argv or __import__("os").environ.get("ECO_SKIP_TESTS") == "1"

    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    wall_start = time.perf_counter()
    rss_baseline_kb = read_vm_rss_kb()
    sampler = RssSampler().start()
    timings: dict[str, float] = {}
    stage_ok: dict[str, bool] = {}

    def stage(name: str, fn):
        t0 = time.perf_counter()
        try:
            ret = fn()
            stage_ok[name] = True
            return ret
        except Exception as exc:  # noqa: BLE001
            stage_ok[name] = False
            timings[name] = time.perf_counter() - t0
            print(f"[stage FAIL] {name}: {type(exc).__name__}: {exc}", file=sys.stderr)
            raise
        finally:
            timings[name] = time.perf_counter() - t0

    # 生成脚本按路径加载（scripts/ 不是包）。
    gen_path = REPO_ROOT / "scripts" / "generate_fixed_samples.py"
    gen_spec = importlib.util.spec_from_file_location("fixed_sample_generator", gen_path)
    gen_mod = importlib.util.module_from_spec(gen_spec)
    assert gen_spec.loader is not None
    gen_spec.loader.exec_module(gen_mod)

    manifest = stage("generate", gen_mod.generate_all)
    from eco_abundance.pipeline import run_pipeline
    pipeline_info = stage("pipeline", run_pipeline)
    stage("reference", run_reference_stage)
    from eco_abundance.verification import run_verification
    verification = stage("verification", run_verification)

    tests_info = {"skipped": True}
    if not skip_tests:
        tests_info = stage("unit_tests", run_unit_tests)

    sampler.stop()
    wall = time.perf_counter() - wall_start
    ru_maxrss_kb = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    stats = {
        "wall_seconds": wall,
        "stage_seconds": timings,
        "stage_ok": stage_ok,
        "rss_baseline_kb_after_imports": rss_baseline_kb,
        "rss_peak_sampled_kb": sampler.peak_kb,
        "rss_growth_kb": max(0, sampler.peak_kb - rss_baseline_kb),
        "ru_maxrss_kb": ru_maxrss_kb,
        "pipeline": pipeline_info,
        "manifest_seed_count": manifest.get("seed_count"),
        "verification_passed": bool(verification.get("passed")),
        "scenario_passed": verification["scenario_suite"]["all_passed"],
        "reconciliation_max_abs_error": verification["reconciliation"]["max_abs_error"],
        "coverage_slot_ci95": verification["coverage"]["slot_ci95_coverage"],
        "coverage_slot_ci90": verification["coverage"]["slot_ci90_coverage"],
        "unit_tests": tests_info,
        "limits": {"wall_seconds_max": 22.0, "rss_growth_kb_max": 64 * 1024},
        "limit_check": {
            "wall_within_22s": wall <= 22.0,
            "rss_growth_within_64MiB": max(0, sampler.peak_kb - rss_baseline_kb) <= 64 * 1024,
        },
    }
    with (ARTIFACT_DIR / "run_stats.json").open("w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")

    print("\n===== ROUND SUMMARY =====")
    print(f"wall={wall:.2f}s (limit 22s -> {stats['limit_check']['wall_within_22s']})")
    print(f"rss baseline={rss_baseline_kb} KiB peak={sampler.peak_kb} KiB "
          f"growth={stats['rss_growth_kb']} KiB (limit 65536 -> "
          f"{stats['limit_check']['rss_growth_within_64MiB']}); ru_maxrss={ru_maxrss_kb} KiB")
    print(f"verification passed={stats['verification_passed']} "
          f"(scenarios={stats['scenario_passed']}, "
          f"ref max abs err={stats['reconciliation_max_abs_error']:.2e}, "
          f"coverage ci90={stats['coverage_slot_ci90']:.3f} ci95={stats['coverage_slot_ci95']:.3f})")
    if not skip_tests:
        print(f"unit tests: run={tests_info['tests_run']} failures={tests_info['failures']} "
              f"errors={tests_info['errors']} ok={tests_info['successful']}")
    ok = (stats["verification_passed"] and tests_info.get("successful", True)
          and all(stage_ok.values()))
    print(f"ROUND {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
