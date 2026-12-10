"""命令行入口：python -m eco_abundance.cli <stage>

stage: generate | pipeline | reference | verify | scenarios | tests | all
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:  # 支持 `python /path/to/eco_abundance/cli.py` 任意 cwd
    sys.path.insert(0, str(REPO_ROOT))


def _load_script_module(name: str, rel_path: str):
    path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def cmd_generate(_args) -> int:
    mod = _load_script_module("fixed_sample_generator_cli", "scripts/generate_fixed_samples.py")
    mod.generate_all()
    return 0


def cmd_pipeline(_args) -> int:
    from eco_abundance.pipeline import run_pipeline
    print(run_pipeline())
    return 0


def cmd_reference(_args) -> int:
    mod = _load_script_module("reference_oracle_cli", "tools/reference_recompute.py")
    return int(mod.main())


def cmd_verify(_args) -> int:
    from eco_abundance.verification import run_verification
    report = run_verification()
    print(f"verification passed={report['passed']}")
    return 0 if report["passed"] else 1


def cmd_scenarios(_args) -> int:
    from eco_abundance.scenario_suite import run_scenario_suite
    report = run_scenario_suite()
    print(f"scenarios {report['passed_count']}/{report['total_count']} passed "
          f"all_passed={report['all_passed']}")
    return 0 if report["all_passed"] else 1


def cmd_tests(_args) -> int:
    suite = unittest.TestLoader().discover(str(REPO_ROOT / "tests"), top_level_dir=str(REPO_ROOT))
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    return 0 if result.wasSuccessful() else 1


def cmd_all(_args) -> int:
    run_all = _load_script_module("run_all_cli", "scripts/run_all.py")
    return int(run_all.main())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eco_abundance")
    sub = parser.add_subparsers(dest="stage", required=True)
    for name, fn in (("generate", cmd_generate), ("pipeline", cmd_pipeline),
                     ("reference", cmd_reference), ("verify", cmd_verify),
                     ("scenarios", cmd_scenarios), ("tests", cmd_tests),
                     ("all", cmd_all)):
        p = sub.add_parser(name)
        p.set_defaults(func=fn)
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
