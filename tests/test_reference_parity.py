"""独立参照实现与主实现的直接对照测试（不依赖 artifacts 产物）。"""
import importlib.util
import math
import unittest
from pathlib import Path

from eco_abundance import scenarios as SCN
from eco_abundance.generator import generate_panel
from eco_abundance.reports import build_report

REPO_ROOT = Path(__file__).resolve().parents[1]


def load_reference():
    path = REPO_ROOT / "tools" / "reference_recompute.py"
    spec = importlib.util.spec_from_file_location("reference_oracle_test", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


REF = load_reference()


def max_abs_diff(main, ref, path=""):
    worst = 0.0
    if isinstance(ref, dict):
        for k, v in ref.items():
            worst = max(worst, max_abs_diff(main.get(k), v, f"{path}.{k}"))
    elif isinstance(ref, list):
        for i, v in enumerate(ref):
            worst = max(worst, max_abs_diff(main[i] if i < len(main) else None, v, f"{path}[{i}]"))
    elif isinstance(ref, (int, float)) and isinstance(main, (int, float)) and not isinstance(ref, bool):
        worst = abs(float(main) - float(ref))
    elif main != ref:
        raise AssertionError(f"scalar mismatch at {path}: main={main!r} ref={ref!r}")
    return worst


class TestReferenceParity(unittest.TestCase):
    def check_dataset(self, ds):
        main = build_report(ds)
        ref = REF.recompute_dataset(ds)
        # 顶层身份字段一致。
        self.assertEqual(main["contract_version"], ref["contract_version"])
        self.assertEqual(main["dataset_sha256"], ref["dataset_sha256"])
        self.assertEqual(main["audit"], ref["audit"])
        worst = max_abs_diff(main, ref)
        self.assertLess(worst, 1e-9, f"max numeric diff {worst}")
        # 判定结论必须逐字一致（布尔/级别）。
        self.assertEqual(main["decision"]["alert_level"], ref["decision"]["alert_level"])
        self.assertEqual(main["decision"]["recommend_update"],
                         ref["decision"]["recommend_update"])

    def test_hand_scenarios_parity(self):
        for ds in (SCN.contrast_dataset("STABLE"), SCN.contrast_dataset("VARIABLE"),
                   SCN.signing_case_v1(), SCN.signing_case_v2(),
                   SCN.invariant_duplicates(), SCN.invariant_empty_omit(),
                   SCN.edge_single_group(), SCN.edge_no_data(), SCN.edge_all_void(),
                   SCN.isolation_v2()):
            with self.subTest(dataset=ds["dataset_id"]):
                self.check_dataset(ds)

    def test_fixed_seed_panel_parity(self):
        ds = generate_panel(10000)
        self.check_dataset(ds)
        # 种子可重放：同种子两次生成的条目完全一致。
        again = generate_panel(10000)
        self.assertEqual(ds["entries"], again["entries"])

    def test_constants_match_contract(self):
        from eco_abundance import contract as c
        self.assertEqual(REF.Z95, c.Z95)
        self.assertEqual(REF.Z90, c.Z90)
        self.assertEqual(REF.SLOTS, list(c.SLOTS))
        self.assertEqual(REF.ACTION_TAU, c.ACTION_TAU)


if __name__ == "__main__":
    unittest.main()
