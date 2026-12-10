"""合法版本归并、精确重复计数与稳定排序的单元测试。"""
import random
import unittest

from eco_abundance.model import (
    DataContractError,
    resolve_observations,
    sort_entries,
)


def row(**overrides):
    base = {
        "record_id": "R1",
        "observation_id": "O1",
        "group_id": "G1",
        "slot": "T01",
        "visit_seq": 1,
        "count": 12,
        "recorder_id": "REC-A",
        "version": 1,
        "state": "valid",
        "uploaded_at": "2026-01-05T08:00:00Z",
    }
    base.update(overrides)
    return base


class TestDedupAndVersions(unittest.TestCase):
    def test_exact_duplicate_uploads_count_once(self):
        rows = [
            row(record_id="R-A", recorder_id="REC-A"),
            row(record_id="R-B", recorder_id="REC-B",
                uploaded_at="2026-01-05T08:40:00Z"),
        ]
        canonical, audit = resolve_observations(rows)
        self.assertEqual(len(canonical), 1)
        self.assertEqual(canonical[0].count, 12)
        self.assertEqual(canonical[0].duplicate_uploads, 2)
        self.assertEqual(audit.exact_duplicate_collapsed, 1)
        self.assertEqual(audit.valid_rows, 2)
        self.assertEqual(audit.canonical_observations, 1)

    def test_version_chain_uses_legal_valid_version(self):
        rows = [
            row(record_id="R-v1", version=1, state="superseded", count=99),
            row(record_id="R-v2", version=2, state="valid", count=12,
                uploaded_at="2026-01-06T09:00:00Z"),
        ]
        canonical, audit = resolve_observations(rows)
        self.assertEqual(len(canonical), 1)
        self.assertEqual(canonical[0].count, 12)
        self.assertEqual(audit.superseded_excluded, 1)

    def test_void_only_observation_has_no_canonical(self):
        rows = [row(record_id="R-x", state="void", count=99)]
        canonical, audit = resolve_observations(rows)
        self.assertEqual(canonical, [])
        self.assertEqual(audit.observations_without_valid_version, 1)
        self.assertEqual(audit.void_excluded, 1)

    def test_conflicting_valid_counts_arbitrate_by_version_then_record(self):
        rows = [
            row(record_id="R-low", version=1, count=10),
            row(record_id="R-high-v2", version=2, count=30),
        ]
        canonical, audit = resolve_observations(rows)
        self.assertEqual(canonical[0].count, 30)
        self.assertTrue(canonical[0].arbitrated)
        self.assertEqual(audit.arbitrated_conflicts, 1)

        # 同版本冲突时取 record_id 字典序最小。
        rows2 = [
            row(record_id="R-Z", version=1, count=1),
            row(record_id="R-A", version=1, count=2),
        ]
        c2, _ = resolve_observations(rows2)
        self.assertEqual(c2[0].count, 2)

    def test_distinct_visits_same_group_slot_kept(self):
        rows = [
            row(record_id="R1", observation_id="O-V1", visit_seq=1, count=10),
            row(record_id="R2", observation_id="O-V2", visit_seq=2, count=14),
        ]
        canonical, _ = resolve_observations(rows)
        self.assertEqual({o.count for o in canonical}, {10, 14})
        self.assertEqual(len(canonical), 2)

    def test_stable_order_independent_of_input_shuffle(self):
        rows = [
            row(record_id=f"R-{i}", observation_id=f"O-{i % 3}",
                group_id=f"G{i % 4}", slot=f"T{(i % 6) + 1:02d}",
                visit_seq=(i % 2) + 1, count=i)
            for i in range(30)
        ]
        ordered_a = [e.record_id for e in sort_entries(rows)]
        shuffled = rows[:]
        random.Random(7).shuffle(shuffled)
        ordered_b = [e.record_id for e in sort_entries(shuffled)]
        self.assertEqual(ordered_a, ordered_b)
        # 排序键：时点 T01 在前。
        self.assertEqual(sort_entries(rows)[0].slot, "T01")

    def test_invalid_inputs_rejected(self):
        with self.assertRaises(DataContractError):
            sort_entries([row(slot="T99")])
        with self.assertRaises(DataContractError):
            sort_entries([row(count=-1)])
        with self.assertRaises(DataContractError):
            sort_entries([row(state="draft")])
        with self.assertRaises(DataContractError):
            sort_entries([row(version=0)])


if __name__ == "__main__":
    unittest.main()
