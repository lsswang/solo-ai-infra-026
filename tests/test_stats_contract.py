"""统计合同的手算核对与核心不变量测试。"""
import math
import unittest

from eco_abundance.contract import Z90, Z95
from eco_abundance.reports import build_report, report_estimate_fingerprint
from eco_abundance import scenarios as SCN


def tiny_dataset(entries, dataset_id="TINY"):
    return {"dataset_id": dataset_id, "contract_version": "ECO-ABUNDANCE-CONTRACT/1.0.0",
            "area_id": "PA-T", "entries": entries}


def one_visit_rows(counts_by_group_slot, slot="T01"):
    rows = []
    for gi, (gid, count) in enumerate(counts_by_group_slot.items()):
        rows.append({
            "record_id": f"R-{gid}", "observation_id": f"O-{gid}-{slot}",
            "group_id": gid, "slot": slot, "visit_seq": 1, "count": count,
            "recorder_id": "REC-T", "version": 1, "state": "valid",
            "uploaded_at": "2026-01-05T08:00:00Z",
        })
    return rows


class TestHandCalculation(unittest.TestCase):
    def test_three_groups_known_mean_variance_bounds(self):
        ds = tiny_dataset(one_visit_rows({"G1": 10, "G2": 12, "G3": 14}))
        r = build_report(ds)
        t01 = r["slots"]["T01"]
        self.assertAlmostEqual(t01["mean"], 12.0, places=12)
        # 组均值即计数：样本方差 = ((-2)^2+0+2^2)/2 = 4
        self.assertAlmostEqual(t01["between_variance"], 4.0, places=12)
        se = math.sqrt(4.0 / 3.0)
        self.assertAlmostEqual(t01["se"], se, places=12)
        self.assertAlmostEqual(t01["bounds"]["ci95"]["low"], 12 - Z95 * se, places=12)
        self.assertAlmostEqual(t01["bounds"]["ci95"]["high"], 12 + Z95 * se, places=12)
        self.assertAlmostEqual(t01["bounds"]["ci90"]["half_width"], Z90 * se, places=12)
        self.assertEqual(t01["group_count"], 3)

    def test_empty_batch_explicit_null(self):
        ds = tiny_dataset([])
        r = build_report(ds)
        for s in ("T01", "T06"):
            self.assertEqual(r["slots"][s]["status"], "no_data")
            self.assertIsNone(r["slots"][s]["bounds"])
        self.assertFalse(r["decision"]["scope_complete"])
        self.assertEqual(r["decision"]["alert_level"], "insufficient_data")

    def test_single_group_conservative_floor(self):
        ds = SCN.edge_single_group()
        r = build_report(ds)
        for s in ("T01", "T02"):
            slot = r["slots"][s]
            self.assertEqual(slot["status"], "single_group")
            self.assertIsNone(slot["between_variance"])
            self.assertGreaterEqual(slot["interval_width_ci95"], 2 * Z95 - 1e-9)
        self.assertEqual(r["change"]["status"], "single_group")
        self.assertAlmostEqual(r["change"]["se_delta"], math.sqrt(2.0), places=12)

    def test_duplicates_do_not_change_fingerprint(self):
        r_clean = build_report(SCN.invariant_clean())
        r_dup = build_report(SCN.invariant_duplicates())
        self.assertEqual(report_estimate_fingerprint(r_clean),
                         report_estimate_fingerprint(r_dup))
        # 审计层确实看到了重复行，但规范观测数不变。
        self.assertEqual(r_clean["audit"]["canonical_observations"],
                         r_dup["audit"]["canonical_observations"])
        self.assertGreater(r_dup["audit"]["exact_duplicate_collapsed"], 0)

    def test_empty_variant_blocks_scope(self):
        for ds in (SCN.invariant_empty_omit(), SCN.invariant_empty_void()):
            r = build_report(ds)
            self.assertEqual(r["slots"]["T04"]["status"], "no_data")
            self.assertEqual(r["decision"]["missing_slots"], ["T04"])

    def test_contrast_same_mean_different_interval(self):
        ra = build_report(SCN.contrast_dataset("STABLE"))
        rb = build_report(SCN.contrast_dataset("VARIABLE"))
        for s in ("T01", "T06"):
            self.assertAlmostEqual(ra["slots"][s]["mean"], 17.0, places=9)
            self.assertAlmostEqual(rb["slots"][s]["mean"], 17.0, places=9)
        wa = ra["change"]["bounds"]["ci95"]["high"] - ra["change"]["bounds"]["ci95"]["low"]
        wb = rb["change"]["bounds"]["ci95"]["high"] - rb["change"]["bounds"]["ci95"]["low"]
        self.assertGreater(wb, 3 * wa)
        self.assertGreater(rb["change"]["temporal_within_sd"],
                           3 * ra["change"]["temporal_within_sd"])

    def test_scale_invariance_of_relative_scale_and_alert(self):
        base = SCN.signing_case_v1()
        r0 = build_report(base)
        for k in (3, 7):
            rk = build_report(SCN.scale_dataset(base, k))
            for s in ("T01", "T06"):
                a, b = r0["slots"][s], rk["slots"][s]
                self.assertTrue(math.isclose(b["mean"], k * a["mean"], rel_tol=1e-12, abs_tol=1e-10))
                self.assertTrue(math.isclose(b["se"], k * a["se"], rel_tol=1e-12, abs_tol=1e-10))
            self.assertTrue(math.isclose(rk["change"]["relative_delta"],
                                          r0["change"]["relative_delta"],
                                          rel_tol=1e-12, abs_tol=1e-12))
            self.assertEqual(rk["decision"]["alert_level"], r0["decision"]["alert_level"])
            self.assertEqual(rk["decision"]["recommend_update"],
                             r0["decision"]["recommend_update"])
            # 换回相对尺度：缩放均值 / k 与原均值一致。
            self.assertTrue(math.isclose(rk["slots"]["T06"]["mean"] / k,
                                         r0["slots"]["T06"]["mean"],
                                         rel_tol=1e-12, abs_tol=1e-10))

    def test_group_scope_isolation(self):
        d1, d2 = SCN.isolation_v1(), SCN.isolation_v2()
        excluded = [f"IS{i:02d}" for i in range(1, 11) if i != 7]
        fp1 = report_estimate_fingerprint(build_report(d1, group_ids=excluded))
        fp2 = report_estimate_fingerprint(build_report(d2, group_ids=excluded))
        self.assertEqual(fp1, fp2)
        fp_all1 = report_estimate_fingerprint(build_report(d1))
        fp_all2 = report_estimate_fingerprint(build_report(d2))
        self.assertNotEqual(fp_all1, fp_all2)
        r2 = build_report(d2)
        self.assertAlmostEqual(r2["slots"]["T03"]["group_means"]["IS07"], 15.0)


if __name__ == "__main__":
    unittest.main()
