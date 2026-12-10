#!/usr/bin/env python3
"""常态整回合基准：在当前设备上以子进程跑 scripts/run_all.py，独立测量墙钟与
常驻内存增量，门禁为 wall ≤ 22 s、RSS 增长 ≤ 64 MiB。结果写 artifacts/benchmark.json。

用法：python3 scripts/benchmark.py [--runs N]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
LIMIT_WALL_S = 22.0
LIMIT_RSS_GROWTH_KB = 64 * 1024


def vm_rss_kb(pid: int) -> int:
    try:
        for line in (Path("/proc") / str(pid) / "status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except OSError:
        return 0
    return 0


def run_once() -> dict:
    cmd = [sys.executable, str(REPO_ROOT / "scripts" / "run_all.py")]
    wall0 = time.perf_counter()
    proc = subprocess.Popen(cmd, cwd=str(REPO_ROOT), stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True)
    baseline = vm_rss_kb(proc.pid)
    peak = baseline
    while proc.poll() is None:
        peak = max(peak, vm_rss_kb(proc.pid))
        time.sleep(0.005)
    wall = time.perf_counter() - wall0
    out = proc.stdout.read() if proc.stdout else ""
    returncode = proc.wait()
    # 子进程结束后再读一次 run_stats（若有）。
    stats_path = REPO_ROOT / "artifacts" / "run_stats.json"
    inner = json.loads(stats_path.read_text(encoding="utf-8")) if stats_path.exists() else {}
    return {
        "returncode": returncode,
        "outer_wall_seconds": wall,
        "rss_baseline_kb": baseline,
        "rss_peak_kb_sampled": peak,
        "rss_growth_kb": max(0, peak - baseline),
        "inner_wall_seconds": inner.get("wall_seconds"),
        "inner_limit_check": inner.get("limit_check"),
        "verification_passed": inner.get("verification_passed"),
        "output_tail": "\n".join(out.splitlines()[-25:]),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=1)
    args = ap.parse_args()
    runs = [run_once() for _ in range(max(1, args.runs))]
    best_wall = min(r["outer_wall_seconds"] for r in runs)
    max_growth = max(r["rss_growth_kb"] for r in runs)
    all_rc = all(r["returncode"] == 0 for r in runs)
    passed = all_rc and best_wall <= LIMIT_WALL_S and max_growth <= LIMIT_RSS_GROWTH_KB
    result = {
        "device": {"python": sys.version.split()[0], "platform": sys.platform,
                   "cpu_count": __import__("os").cpu_count()},
        "limits": {"wall_seconds_max": LIMIT_WALL_S, "rss_growth_kb_max": LIMIT_RSS_GROWTH_KB,
                   "rss_growth_mib_max": 64},
        "runs": runs,
        "best_outer_wall_seconds": best_wall,
        "max_rss_growth_kb": max_growth,
        "max_rss_growth_mib": max_growth / 1024,
        "passed": passed,
    }
    out_path = REPO_ROOT / "artifacts" / "benchmark.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                        encoding="utf-8")
    print(f"benchmark: runs={len(runs)} best_wall={best_wall:.2f}s "
          f"max_rss_growth={max_growth/1024:.1f} MiB returncodes={[r['returncode'] for r in runs]}")
    print(f"limits wall<=22s rss<=64MiB -> {'PASS' if passed else 'FAIL'}")
    print(f"detail -> {out_path.relative_to(REPO_ROOT)}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
