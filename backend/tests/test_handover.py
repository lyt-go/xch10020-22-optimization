"""岩样移交与接样回归测试（标准库 unittest，不依赖额外包）。

运行：cd backend && .venv/bin/python -m unittest discover -s tests -v
每次运行使用临时 SQLite 文件，不污染 runtime/workbench.sqlite3。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

# store / handover_store 在 import 时读取该环境变量，必须先设置。
_TEMP_DIR = tempfile.TemporaryDirectory()
os.environ["WORKBENCH_DB"] = str(Path(_TEMP_DIR.name) / "handover-test.sqlite3")

from app.services import handover  # noqa: E402


class HandoverTest(unittest.TestCase):
    def setUp(self) -> None:
        # 每个用例前清空并重建移交表；sqlite 文件里的通用模块表（岩样、试验）保留，
        # 这样“已有按旧袋标录入的试验”这类场景每次都能复现。
        with handover.handover_store.edit() as db:
            for table in (
                "handover_attempt",
                "handover_acceptance",
                "handover_manifest_item",
                "handover_manifest",
                "handover_bag_label",
                "handover_delivery",
            ):
                db.execute(f"DELETE FROM {table}")
        handover.handover_store._init()

    def _manifest(self, key: str, holes: list[str]):
        manifest, reused = handover.create_manifest(request_key=key, boreholes=holes)
        return manifest, reused

    def test_same_number_different_holes_are_distinct_deliveries(self):
        manifest, _ = self._manifest("k-same-no", ["BH-23", "BH-28"])
        items = {(item["borehole"], item["rock_sample_no"]): item for item in manifest["items"]}
        self.assertEqual(set(items), {("BH-23", "R-55"), ("BH-28", "R-55")})
        self.assertNotEqual(
            items[("BH-23", "R-55")]["delivery_id"], items[("BH-28", "R-55")]["delivery_id"]
        )
        self.assertEqual(items[("BH-23", "R-55")]["rock_sample_id"], 4)
        self.assertEqual(items[("BH-28", "R-55")]["rock_sample_id"], 5)

    def test_manifest_retry_is_idempotent_and_does_not_pull_other_holes(self):
        first, reused = self._manifest("retry-key", ["BH-23"])
        self.assertFalse(reused)
        retried, reused = self._manifest("retry-key", ["BH-28"])
        self.assertTrue(reused)
        self.assertEqual(retried["manifest_no"], first["manifest_no"])
        self.assertEqual(
            [(item["borehole"], item["rock_sample_no"]) for item in retried["items"]],
            [("BH-23", "R-55")],
        )

    def test_stale_label_is_rejected_with_acceptable_label(self):
        manifest, _ = self._manifest("stale", ["BH-23"])
        result = handover.accept(
            manifest_no=manifest["manifest_no"],
            delivery_id="DLV-BH23-R55",
            scanned_label="R-56",
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["outcome"], "label_superseded")
        self.assertEqual(result["acceptable_label"]["label_no"], "R-55")
        self.assertEqual(result["acceptable_label"]["version"], 2)
        self.assertEqual(result["stale_label"]["status"], "已作废")

    def test_label_of_other_hole_is_not_the_same_sample(self):
        manifest, _ = self._manifest("cross-hole", ["BH-23"])
        result = handover.accept(
            manifest_no=manifest["manifest_no"],
            delivery_id="DLV-BH23-R55",
            scanned_label="R-55",
            borehole="BH-28",
        )
        self.assertEqual(result["outcome"], "not_same_sample")

    def test_one_delivery_is_accepted_once_across_two_manifests(self):
        first, _ = self._manifest("race-a", ["BH-23"])
        second, _ = self._manifest("race-b", ["BH-23"])
        accepted = handover.accept(
            manifest_no=first["manifest_no"],
            delivery_id="DLV-BH23-R55",
            scanned_label="R-55",
        )
        self.assertTrue(accepted["ok"])
        lab_count = len(handover._module_rows(
            handover.handover_store.connect(), "lab_test"
        ))
        repeat = handover.accept(
            manifest_no=second["manifest_no"],
            delivery_id="DLV-BH23-R55",
            scanned_label="R-55",
        )
        self.assertEqual(repeat["outcome"], "already_accepted")
        self.assertEqual(repeat["acceptance"]["manifest_no"], first["manifest_no"])
        self.assertEqual(
            len(handover._module_rows(handover.handover_store.connect(), "lab_test")),
            lab_count,
        )

    def test_acceptance_keeps_manifest_and_label_snapshot(self):
        manifest, _ = self._manifest("snapshot", ["BH-23"])
        accepted = handover.accept(
            manifest_no=manifest["manifest_no"],
            delivery_id="DLV-BH23-R55",
            scanned_label="R-55",
        )
        snapshot = handover.get_acceptance(accepted["acceptance_id"])["snapshot"]
        self.assertEqual(snapshot["manifest_no"], manifest["manifest_no"])
        self.assertEqual(snapshot["accepted_label"]["label_no"], "R-55")
        self.assertEqual(snapshot["accepted_label"]["version"], 2)
        trace = handover.delivery_trace("DLV-BH23-R55")
        self.assertIn(manifest["manifest_no"], trace["manifests"])
        self.assertEqual(trace["rock_sample_record"]["id"], 4)

    def test_test_recorded_under_stale_label_needs_original_label_review(self):
        manifest, _ = self._manifest("review", ["BH-23"])
        accepted = handover.accept(
            manifest_no=manifest["manifest_no"],
            delivery_id="DLV-BH23-R55",
            scanned_label="R-55",
        )
        # 种子数据里 BH-23/R-55 已有一条按 R-56 录入的试验，不能重复开试验。
        self.assertTrue(accepted["review_original_label"])
        self.assertEqual(accepted["lab_test"]["试验编号"], "LAB-20261130-03")
        reviewed = handover.review_acceptance(
            accepted["acceptance_id"], reviewer="质量员", note="R-56 系误贴"
        )
        self.assertFalse(reviewed["review_original_label"])
        self.assertEqual(reviewed["reviewed_by"], "质量员")


if __name__ == "__main__":
    unittest.main()
