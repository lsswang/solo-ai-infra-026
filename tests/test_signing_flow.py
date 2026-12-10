"""签发闸门、不可维护状态与单计数更正翻转的测试（使用临时归档目录）。"""
import tempfile
import unittest
from pathlib import Path

from eco_abundance import scenarios as SCN
from eco_abundance.reports import build_report
from eco_abundance.signing import SigningAuthority, SigningBlocked, SigningRejected, SigningRequest


class TestSigningAuthority(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.auth = SigningAuthority(root=Path(self.tmp.name) / "signing", reset=True)
        self.ds = SCN.signing_case_v1()
        self.report = build_report(self.ds)

    def tearDown(self):
        self.tmp.cleanup()

    def test_correction_flips_near_threshold_decision(self):
        r1 = build_report(SCN.signing_case_v1())
        r2 = build_report(SCN.signing_case_v2())
        self.assertEqual(r1["decision"]["alert_level"], "action")
        self.assertTrue(r1["decision"]["recommend_update"])
        m1 = r1["decision"]["threshold_margin_ci95_low"]
        self.assertTrue(0.0 < m1 < 0.01)  # 确实贴近阈值
        self.assertEqual(r2["decision"]["alert_level"], "watch")
        self.assertFalse(r2["decision"]["recommend_update"])
        self.assertLess(r2["decision"]["threshold_margin_ci95_low"], 0.0)
        # 唯一变化的组摘要。
        self.assertAlmostEqual(
            r1["slots"]["T06"]["group_means"][SCN.SIGN_CORRECTION_GROUP_ID],
            SCN.SIGN_WRONG_COUNT)
        self.assertAlmostEqual(
            r2["slots"]["T06"]["group_means"][SCN.SIGN_CORRECTION_GROUP_ID],
            SCN.SIGN_CORRECTED_COUNT)

    def test_sign_issue_then_lock_blocks_new_signing_but_history_viewable(self):
        self.auth.set_maintainable("PA-SIGN", SCN.SIGN_DATE, True)
        req = SigningRequest("REQ-1", "PA-SIGN", SCN.SIGN_DATE, self.report["report_id"])
        signed = self.auth.sign(req, self.report)
        self.assertEqual(signed["status"], "issued")
        self.assertTrue(SigningAuthority.verify_seal(signed))
        self.assertEqual(len(self.auth.list_signed()), 1)

        # 锁区：仅状态变更。
        self.auth.set_maintainable("PA-SIGN", SCN.SIGN_DATE, False)
        req2 = SigningRequest("REQ-2", "PA-SIGN", SCN.SIGN_DATE, self.report["report_id"])
        with self.assertRaises(SigningBlocked):
            self.auth.sign(req2, self.report)
        # 历史件仍可查看、封印有效、归档仍只有一份。
        viewed = self.auth.view_signed(signed["sign_id"])
        self.assertEqual(viewed["sign_id"], signed["sign_id"])
        self.assertTrue(SigningAuthority.verify_seal(viewed))
        self.assertEqual(len(self.auth.list_signed()), 1)
        self.assertTrue(any(e["event"] == "sign_blocked" for e in self.auth.ledger_events()))

    def test_incomplete_scope_rejected_before_gate(self):
        nodata = build_report(SCN.edge_no_data())
        self.auth.set_maintainable("PA-EDGE", SCN.SIGN_DATE, True)
        req = SigningRequest("REQ--NODATA", "PA-EDGE", SCN.SIGN_DATE, nodata["report_id"])
        with self.assertRaises(SigningRejected):
            self.auth.sign(req, nodata)
        self.assertEqual(self.auth.list_signed(), [])

    def test_watch_decision_not_signed_as_update(self):
        r2 = build_report(SCN.signing_case_v2())
        self.auth.set_maintainable("PA-SIGN", SCN.SIGN_DATE, True)
        req = SigningRequest("REQ-WATCH", "PA-SIGN", SCN.SIGN_DATE, r2["report_id"])
        with self.assertRaises(SigningRejected):
            self.auth.sign(req, r2)
        self.assertEqual(self.auth.list_signed(), [])


if __name__ == "__main__":
    unittest.main()
