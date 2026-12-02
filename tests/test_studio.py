from __future__ import annotations

import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from subtitle_studio import FontStudio, LayoutProfile  # noqa: E402
from subtitle_studio.acceptance import run_acceptance  # noqa: E402
from subtitle_studio.errors import (  # noqa: E402
    InsufficientWeightError,
    MixedBagImmutableError,
    PackageQuotaError,
    StaleAdmissionError,
    StaleReceiptError,
)
from subtitle_studio.recycling import (  # noqa: E402
    CLASSROOM,
    SIMULATION,
    UNKNOWN,
    Corner,
    InkCalibration,
    Region,
    ink_contacts,
)
from subtitle_studio.recycling_acceptance import LESSON_CALIBRATION, restamp_package  # noqa: E402

PACKAGES = ROOT / "packages"


class StudioTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.studio = FontStudio(store_dir=self.tmp.name)
        self.fangyuan = self.studio.import_path(PACKAGES / "fangyuan.json")
        self.gewu = self.studio.import_path(PACKAGES / "gewu.json")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_built_in_acceptance_narrative(self) -> None:
        result = run_acceptance(verbose=False)
        self.assertTrue(result["ok"])
        self.assertGreaterEqual(len(result["checks"]), 8)

    def test_two_packages_and_persisted_canvas_readback(self) -> None:
        self.assertEqual({p["package_id"] for p in self.studio.list_packages()}, {"fangyuan", "gewu"})
        lock = self.studio.lock_layout("启明学校", package_id="gewu", line_width=16)
        again = self.studio.read_canvas(lock["lock_id"])
        self.assertEqual(again.width, 16)
        self.assertEqual(again.height, 6)
        self.assertEqual(again.matrix, lock["canvas"]["matrix"])
        self.assertTrue(all(g["promised_whole"] for g in lock["glyph_results"]))

        # A new studio process rooted at the same store can read the lock.
        reopened = FontStudio(store_dir=self.tmp.name)
        self.assertEqual(reopened.read_canvas(lock["lock_id"]).matrix, again.matrix)

    def test_self_reference_makes_old_admission_stale(self) -> None:
        old_id = self.fangyuan["admission_id"]
        raw = json.loads((PACKAGES / "fangyuan.json").read_text(encoding="utf-8"))
        mutated = copy.deepcopy(raw)
        mutated["primitives"]["yong"].append({"op": "ref", "ref": "yong"})
        revised = self.studio.import_dict(mutated)

        self.assertIn("永", revised["rejected"])
        with self.assertRaises(StaleAdmissionError):
            self.studio.verify_admission(old_id)

        lock = self.studio.lock_layout("永", package_id="fangyuan", line_width=16)
        glyph = lock["glyph_results"][0]
        self.assertEqual(glyph["outcome"], "substituted")
        self.assertEqual(glyph["requested_attempt"]["failure_reason"], "CycleDetected")
        self.assertEqual(lock["canvas"]["filled_cells"], 6)

        restored = self.studio.import_dict(raw)
        self.assertEqual(restored["content_hash"], self.fangyuan["content_hash"])
        self.assertTrue(self.studio.verify_admission(old_id)["valid"])

    def test_narrow_profile_forces_new_whole_or_fallback_decision(self) -> None:
        wide = self.studio.lock_layout("永", package_id="fangyuan", line_width=16)
        narrow = self.studio.lock_layout("永", package_id="fangyuan", line_width=15)
        self.assertNotEqual(wide["canvas"]["matrix"], narrow["canvas"]["matrix"])
        self.assertEqual(narrow["glyph_results"][0]["outcome"], "substituted")

        whole = self.studio.lock_layout(
            "永",
            package_id="fangyuan",
            line_width=15,
            work_budget=40,
            cell_budget=16,
        )
        self.assertEqual(whole["glyph_results"][0]["outcome"], "committed")
        self.assertEqual(whole["glyph_results"][0]["final_attempt"]["cell_writes"], 13)

    def test_duplicate_condition_records_one_decision(self) -> None:
        pack = {
            "id": "dup",
            "glyphs": {"A": "root"},
            "primitives": {
                "a": [
                    {
                        "op": "branch",
                        "when": {"line_width_lte": 10},
                        "then": [{"op": "square", "x": 0, "y": 0}],
                        "else": [{"op": "square", "x": 0, "y": 4}],
                    }
                ],
                "b": [
                    {
                        "op": "branch",
                        "when": {"max_line_width": 10},
                        "then": [{"op": "square", "x": 2, "y": 0}],
                        "else": [{"op": "square", "x": 2, "y": 4}],
                    }
                ],
                "root": [{"ref": "a"}, {"ref": "b"}],
            },
        }
        self.studio.import_dict(pack)
        lock = self.studio.lock_layout("A", package_id="dup", line_width=10)
        self.assertEqual(len(lock["condition_decisions"]), 1)
        self.assertEqual(lock["condition_decisions"][0]["occurrences"], 2)
        self.assertEqual(lock["condition_decisions"][0]["result"], True)

    def test_classic_cut_is_all_admitted(self) -> None:
        cut = self.studio.classic_cut("fangyuan")
        imported = self.studio.import_dict(cut)
        self.assertEqual(set(imported["classic_glyphs"]), set(cut["glyphs"]))
        lock = self.studio.lock_layout("启明学校", package_id=cut["id"], mode="classic", line_width=16)
        self.assertEqual(lock["promise"], "whole_line_install_time_guaranteed")

    def test_package_byte_quota_checked(self) -> None:
        from subtitle_studio.profiles import ImportLimits

        small = FontStudio(import_limits=ImportLimits(max_package_bytes=128))
        with self.assertRaises(PackageQuotaError):
            small.import_path(PACKAGES / "fangyuan.json")

    def test_profile_rejects_bad_mode(self) -> None:
        with self.assertRaises(ValueError):
            LayoutProfile(text="x", mode="weird")

    # ---------- paper-edge recycling vouchers ----------

    def _lesson_lock(self):
        return self.studio.lock_layout("启明学校", package_id="fangyuan", line_width=16)

    def test_lock_records_real_ink_footprints(self) -> None:
        lock = self._lesson_lock()
        for glyph in lock["glyph_results"]:
            self.assertEqual(glyph["ink"], glyph["rendered_char"])
            self.assertTrue(glyph["footprint"])
            for x, y in glyph["footprint"]:
                self.assertEqual(lock["canvas"]["matrix"][y][x], 1)

    def test_ink_contact_distinguishes_blank_and_sealed_regions(self) -> None:
        lock = self._lesson_lock()
        # Column 3 is blank in the real run; a 1x1 corner there touches no ink.
        self.assertEqual(ink_contacts(lock, Region(3, 0, 4, 1)), {})
        # Cell (8,0) is real 学 ink.
        self.assertEqual(ink_contacts(lock, Region(8, 0, 9, 1)), {"学": [[8, 0]]})

    def test_voucher_allows_classroom_only_without_sealed_ink(self) -> None:
        lock = self._lesson_lock()
        cal = self.studio.recalibration_table(LESSON_CALIBRATION)
        blank = Corner("甲", "c-jia", Region(3, 0, 4, 5), lock["lock_id"], verified=True)
        sealed = Corner("乙", "c-yi", Region(8, 0, 9, 1), lock["lock_id"], verified=True)
        v_blank = self.studio.corner_voucher(blank, calibration=cal)
        v_sealed = self.studio.corner_voucher(sealed, calibration=cal)
        self.assertTrue(v_blank.verified)
        self.assertIn(CLASSROOM, v_blank.allowed)
        self.assertTrue(v_sealed.verified)
        self.assertNotIn(CLASSROOM, v_sealed.allowed)
        self.assertEqual(v_sealed.allowed, frozenset({SIMULATION}))

    def test_unverified_corner_stays_pending(self) -> None:
        lock = self._lesson_lock()
        cal = self.studio.recalibration_table(LESSON_CALIBRATION)
        corner = Corner("庚", "c-geng", Region(0, 0, 1, 1), lock["lock_id"], verified=False)
        v = self.studio.corner_voucher(corner, calibration=cal)
        self.assertEqual(v.status, UNKNOWN)
        self.assertEqual(v.allowed, frozenset())

    def test_wrong_run_yields_pending_voucher(self) -> None:
        lock = self._lesson_lock()
        cal = self.studio.recalibration_table(LESSON_CALIBRATION)
        corner = Corner("甲", "c-jia2", Region(3, 0, 4, 5), "lock_not-this-run", verified=True)
        v = self.studio.corner_voucher(corner, lock=lock, calibration=cal)
        self.assertEqual(v.status, UNKNOWN)

    def test_old_receipt_blocked_by_new_sealed_run(self) -> None:
        lock = self._lesson_lock()
        cal = self.studio.recalibration_table(LESSON_CALIBRATION)
        jia = Corner("甲", "c-jia3", Region(3, 0, 4, 5), lock["lock_id"], verified=True)
        voucher = self.studio.corner_voucher(jia, calibration=cal)
        self.studio.import_dict(restamp_package("封", [(3, 0), (3, 2)]))
        new_lock = self.studio.lock_layout("封", package_id="restamp-5c01", line_width=16)
        with self.assertRaises(StaleReceiptError):
            self.studio.verify_corner_voucher(voucher, current_lock=new_lock, calibration=cal)

    def test_ordinary_bag_signs_only_with_blank_corner(self) -> None:
        lock = self._lesson_lock()
        cal = self.studio.recalibration_table(LESSON_CALIBRATION)
        jia = Corner("甲", "c-jia4", Region(3, 0, 4, 5), lock["lock_id"], verified=True)
        v = self.studio.corner_voucher(jia, calibration=cal)
        station = self.studio.collection_station(LESSON_CALIBRATION)
        bag = station.pre_sort([v], CLASSROOM)
        result = station.deliver(bag.bag_id, CLASSROOM)
        self.assertEqual(result["status"], "delivered")

    def test_sealed_corner_cannot_enter_classroom(self) -> None:
        lock = self._lesson_lock()
        cal = self.studio.recalibration_table(LESSON_CALIBRATION)
        yi = Corner("乙", "c-yi2", Region(8, 0, 9, 1), lock["lock_id"], verified=True)
        v = self.studio.corner_voucher(yi, calibration=cal)
        station = self.studio.collection_station(LESSON_CALIBRATION)
        with self.assertRaises(Exception):
            station.pre_sort([v], CLASSROOM)
        bag = station.pre_sort([v], SIMULATION)
        self.assertEqual(station.deliver(bag.bag_id, SIMULATION)["status"], "delivered")
        blocked = station.deliver(bag.bag_id, CLASSROOM)
        self.assertEqual(blocked["status"], "blocked")
        self.assertEqual(blocked["reason"], "destination_not_permitted")

    def test_mixed_bag_keeps_only_common_destination(self) -> None:
        lock = self._lesson_lock()
        cal = self.studio.recalibration_table(LESSON_CALIBRATION)
        jia = Corner("甲", "c-jia5", Region(3, 0, 4, 5), lock["lock_id"], verified=True)
        yi = Corner("乙", "c-yi3", Region(8, 0, 9, 1), lock["lock_id"], verified=True)
        v_jia = self.studio.corner_voucher(jia, calibration=cal)
        v_yi = self.studio.corner_voucher(yi, calibration=cal)
        station = self.studio.collection_station(LESSON_CALIBRATION)
        bag = station.pre_sort([v_jia], CLASSROOM, bag_id="mix")
        station.add_voucher("mix", v_yi, mix=True)
        self.assertEqual(bag.common_destinations(), frozenset({SIMULATION}))
        self.assertEqual(station.deliver("mix", CLASSROOM)["status"], "blocked")
        with self.assertRaises(MixedBagImmutableError):
            station.relabel("mix", [CLASSROOM])
        self.assertEqual(station.deliver("mix", SIMULATION)["status"], "delivered")

    def test_withdrawal_deducts_real_bag_and_recover_by_receipt(self) -> None:
        lock = self._lesson_lock()
        cal = self.studio.recalibration_table(LESSON_CALIBRATION)
        jia = Corner("甲", "c-jia6", Region(3, 0, 4, 5), lock["lock_id"], verified=True)
        v = self.studio.corner_voucher(jia, calibration=cal)
        station = self.studio.collection_station(LESSON_CALIBRATION)
        station.pre_sort([v], CLASSROOM, bag_id="w")
        station.get_bag("w").remaining_units = 5
        first = station.deliver("w", CLASSROOM, units=2)
        self.assertEqual(first["remaining_units"], 3)
        with self.assertRaises(InsufficientWeightError):
            station.deliver("w", CLASSROOM, units=9)
        recovered = station.recover(first["issue_id"])
        self.assertEqual(recovered["status"], "recovered_per_old_receipt")
        self.assertEqual(station.get_bag("w").remaining_units, 5)

    def test_old_unknown_mixed_stock_unrecoverable(self) -> None:
        station = self.studio.collection_station(LESSON_CALIBRATION)
        station.open_bag(bag_id="legacy", unknown_mixed=True)
        result = station.deliver("legacy", SIMULATION)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "old_mixed_stock_unrecoverable")

    def test_whole_bag_only_refuses_late_single_unit(self) -> None:
        lock = self._lesson_lock()
        cal = self.studio.recalibration_table(LESSON_CALIBRATION)
        c1 = Corner("丙", "c-bing", Region(3, 0, 4, 1), lock["lock_id"], verified=True)
        c2 = Corner("丁", "c-ding", Region(3, 1, 4, 2), lock["lock_id"], verified=True)
        v1 = self.studio.corner_voucher(c1, calibration=cal)
        v2 = self.studio.corner_voucher(c2, calibration=cal)
        station = self.studio.collection_station(LESSON_CALIBRATION)
        bag = station.pre_sort([v1, v2], CLASSROOM, bag_id="whole")
        bag.whole_bag_only = True
        self.assertEqual(station.deliver("whole", CLASSROOM, units=1)["reason"], "whole_bag_only")
        self.assertEqual(station.deliver("whole", CLASSROOM, units=2)["status"], "delivered")

    def test_compose_requires_empty_box_and_paperwork(self) -> None:
        lock = self._lesson_lock()
        cal = self.studio.recalibration_table(LESSON_CALIBRATION)
        c1 = Corner("戊", "c-wu", Region(0, 0, 1, 1), lock["lock_id"], verified=True)
        c2 = Corner("己", "c-ji", Region(1, 0, 2, 1), lock["lock_id"], verified=True)
        v1 = self.studio.corner_voucher(c1, calibration=cal)
        v2 = self.studio.corner_voucher(c2, calibration=cal)
        station = self.studio.collection_station(LESSON_CALIBRATION)
        self.assertEqual(
            station.compose([v1], empty_box=False, paperwork=True, paper_type_ok=True)["status"],
            "deferred",
        )
        composed = station.compose([v1, v2], empty_box=True, paperwork=True, paper_type_ok=True)
        self.assertEqual(composed["status"], "composed")
        self.assertEqual(composed["units"], 2)

    def test_builtin_acceptance_reports_withdrawn_bags(self) -> None:
        result = run_acceptance(verbose=False)
        self.assertTrue(result["ok"])
        self.assertTrue(result["delivered_bag_ids"])


if __name__ == "__main__":
    unittest.main()
