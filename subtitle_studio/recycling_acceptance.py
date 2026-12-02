from __future__ import annotations

from typing import Any

from .errors import (
    InsufficientWeightError,
    MixedBagImmutableError,
    StaleReceiptError,
)
from .recycling import (
    CLASSROOM,
    SIMULATION,
    UNKNOWN,
    Corner,
    Region,
)
from .studio import FontStudio


# Ink calibration used by the offline lesson: ordinary paper inks may go to
# either place, but sealed inks are barred from the ordinary classroom and may
# only go to simulated non-classroom recycling.  In this lesson the 学 ink used
# for 乙 is a sealed ink; 封/密 are the stamps for later, re-inked runs.
LESSON_CALIBRATION: dict[str, Any] = {
    "default": [CLASSROOM, SIMULATION],
    "per_ink": {
        "学": [SIMULATION],  # sealed ink on 乙
        "封": [SIMULATION],  # sealed stamp for a new run
        "密": [SIMULATION],  # sealed ink (alternate stamp)
    },
}


def restamp_package(ink_char: str, cells: list[tuple[int, int]] | None = None) -> dict[str, Any]:
    """A tiny declarative package that stamps sealed ink into a fixed region."""

    if cells is None:
        cells = [(3, 0), (3, 2)]
    return {
        "id": f"restamp-{ord(ink_char):x}",
        "glyphs": {ink_char: "feng", "?": "feng"},
        "primitives": {"feng": [{"op": "square", "x": x, "y": y} for x, y in cells]},
    }


def run_recycling_narrative(studio: FontStudio) -> list[dict[str, Any]]:
    """Exercise the paper-edge recycling rules against real locked editions.

    Returns a list of named checks; raises AssertionError on any violation.
    """

    checks: list[dict[str, Any]] = []

    def check(name: str, detail: dict[str, Any]) -> None:
        checks.append({"step": name, "ok": True, **detail})

    # The real school-name print run: this is the only edition the lesson uses.
    lock = studio.lock_layout("启明学校", package_id="fangyuan", line_width=16)
    lock_id = lock["lock_id"]

    # 甲 comes from a verified, really-locked blank region of the real run.
    # Columns 0..2 hold 启, column 3 is blank in every row.
    jia_region = Region(3, 0, 4, 5)
    jia = Corner(
        name="甲角",
        custody_no="custody-jia",
        region=jia_region,
        source_lock_id=lock_id,
        verified=True,
        weight_units=1,
    )

    # 乙 is the same print run but its region contains sealed ink.
    # 学 occupies columns 8..10 and inks (8,0); take a 1x1 corner on that cell.
    yi_region = Region(8, 0, 9, 1)
    yi = Corner(
        name="乙角",
        custody_no="custody-yi",
        region=yi_region,
        source_lock_id=lock_id,
        verified=True,
        weight_units=1,
    )

    calibration = studio.recalibration_table(LESSON_CALIBRATION)
    v_jia = studio.corner_voucher(jia)
    v_yi = studio.corner_voucher(yi, calibration=calibration)
    v_jia = studio.corner_voucher(jia, calibration=calibration)

    # 甲 is blank -> ordinary paper -> classroom is allowed.
    assert v_jia.verified and v_jia.inks == []
    assert CLASSROOM in v_jia.allowed
    # 乙 touches real sealed ink -> classroom is barred.
    assert v_yi.verified and v_yi.inks == ["学"]
    assert CLASSROOM not in v_yi.allowed
    assert SIMULATION in v_yi.allowed
    check(
        "ordinary_vs_sealed_inks_from_real_lock",
        {
            "jia_inks": v_jia.inks,
            "jia_classroom": CLASSROOM in v_jia.allowed,
            "yi_inks": v_yi.inks,
            "yi_classroom": CLASSROOM in v_yi.allowed,
        },
    )

    # Ordinary bag may only be signed with 甲.
    station = studio.collection_station(LESSON_CALIBRATION)
    ordinary = station.pre_sort([v_jia], CLASSROOM)
    assert ordinary.common_destinations() == frozenset({CLASSROOM, SIMULATION})
    blocked = station.deliver(ordinary.bag_id, CLASSROOM)
    assert blocked["status"] == "delivered"
    check("ordinary_bag_signs_only_with_jia", {"bag": ordinary.bag_id, "units": blocked["units"]})

    # A separate corner bag can hold 乙 for simulation-only delivery.
    sim_bag = station.pre_sort([v_yi], SIMULATION)
    sim = station.deliver(sim_bag.bag_id, SIMULATION)
    assert sim["status"] == "delivered"
    # The whole bag's allowed destination still excludes the classroom.
    assert CLASSROOM not in station.get_bag(sim_bag.bag_id).common_destinations()
    check("sealed_corner_goes_only_to_simulation", {"bag": sim_bag.bag_id})

    # ---- New print run stamps sealed ink into 甲's formerly blank region ----
    restamp = studio.import_dict(restamp_package("封", [(3, 0), (3, 2)]))
    new_lock = studio.lock_layout("封", package_id=restamp["package_id"], line_width=16)
    # Old voucher against the new edition must be rejected, not silently reused.
    stale = False
    try:
        studio.verify_corner_voucher(v_jia, current_lock=new_lock, calibration=LESSON_CALIBRATION)
    except StaleReceiptError:
        stale = True
    assert stale, "old receipt must not be honoured against a re-inked run"
    check(
        "old_receipt_blocked_by_new_sealed_stamp",
        {"old_run": lock_id, "new_run": new_lock["lock_id"], "blocked": stale},
    )

    # ---- Relabel attempt: truly mix 乙 into 甲's bag; ordinary cannot be met ----
    relabel_station = studio.collection_station(LESSON_CALIBRATION)
    mixed_bag = relabel_station.pre_sort([v_jia], CLASSROOM, bag_id="mixed_bag")
    relabel_station.add_voucher("mixed_bag", v_yi, mix=True)  # real physical mixing
    assert mixed_bag.common_destinations() == frozenset({SIMULATION})
    # Correcting the paper label must not split it back into clean corners.
    immutable = False
    try:
        relabel_station.relabel("mixed_bag", [CLASSROOM])
    except MixedBagImmutableError:
        immutable = True
    assert immutable
    # Ordinary booking can no longer be met; only the whole-bag common
    # destination (simulation) remains.
    assert relabel_station.deliver("mixed_bag", CLASSROOM)["status"] == "blocked"
    assert relabel_station.deliver("mixed_bag", SIMULATION)["status"] == "delivered"
    check(
        "mixed_bag_only_common_destination",
        {
            "common": sorted(mixed_bag.common_destinations()),
            "ordinary_blocked": True,
            "simulation_delivered": True,
        },
    )

    # ---- Two compliant one-unit corners, each already sealed, whole-bag only ----
    zhen_region = Region(12, 4, 13, 5)  # a real inked cell of 校, ordinary ink
    zhen = Corner("丙角", "custody-zhen", zhen_region, lock_id, verified=True, weight_units=1, sealed_unit=True)
    ding = Corner("丁角", "custody-ding", Region(14, 4, 15, 5), lock_id, verified=True, weight_units=1, sealed_unit=True)
    v_zhen = studio.corner_voucher(zhen, calibration=LESSON_CALIBRATION)
    v_ding = studio.corner_voucher(ding, calibration=LESSON_CALIBRATION)
    # Each is ordinary (no sealed ink) so a common destination exists.
    assert CLASSROOM in v_zhen.allowed and CLASSROOM in v_ding.allowed

    whole_station = studio.collection_station(LESSON_CALIBRATION)
    whole_bag = whole_station.pre_sort([v_zhen, v_ding], CLASSROOM, bag_id="whole_bag")
    whole_bag.whole_bag_only = True
    # A late booking for only one unit is refused (whole bag = two units).
    one_unit = whole_station.deliver("whole_bag", CLASSROOM, units=1)
    assert one_unit["status"] == "blocked" and one_unit["reason"] == "whole_bag_only"
    # Exactly two units may be delivered as one bag.
    two_units = whole_station.deliver("whole_bag", CLASSROOM, units=2)
    assert two_units["status"] == "delivered" and two_units["units"] == 2
    check("sealed_one_unit_corners_whole_bag_only", {"one_unit": one_unit["reason"], "delivered_units": 2})

    # ---- Small pre-sealed bag stays held; separately boxed + empty box -> compose ----
    # Leftover already-small-bagged corner must remain held.
    held = whole_station.pre_sort(
        [v_yi], SIMULATION, bag_id="held_small_bag"
    )
    assert whole_station.get_bag("held_small_bag").remaining_units == 1
    # Separately boxed corners with a real empty bag and full paperwork compose.
    compose_station = studio.collection_station(LESSON_CALIBRATION)
    v_p = studio.corner_voucher(
        Corner("戊角", "custody-wu", Region(0, 0, 1, 1), lock_id, verified=True), calibration=LESSON_CALIBRATION
    )
    v_q = studio.corner_voucher(
        Corner("己角", "custody-ji", Region(2, 0, 3, 1), lock_id, verified=True), calibration=LESSON_CALIBRATION
    )
    composed = compose_station.compose([v_p, v_q], empty_box=True, paperwork=True, paper_type_ok=True)
    assert composed["status"] == "composed" and composed["units"] == 2
    deferred = compose_station.compose(
        [v_p], empty_box=False, paperwork=True, paper_type_ok=True
    )
    assert deferred["status"] == "deferred"
    check(
        "small_bag_held_and_empty_box_allows_composition",
        {"held_bag": "held_small_bag", "composed": composed["bag_id"], "deferred": deferred["reason"]},
    )

    # ---- Unknown print run / region stays pending verification ----
    unknown_corner = Corner("庚角", "custody-geng", Region(0, 0, 1, 1), lock_id, verified=False)
    v_unknown = studio.corner_voucher(unknown_corner, calibration=LESSON_CALIBRATION)
    assert v_unknown.status == UNKNOWN and v_unknown.allowed == frozenset()
    pending_station = studio.collection_station(LESSON_CALIBRATION)
    # A corner whose run/region was never proven cannot be pre-sorted into a
    # destination; it is held and delivery stays pending verification.
    pre_sort_refused = False
    try:
        pending_station.pre_sort([v_unknown], CLASSROOM)
    except Exception as exc:  # UnknownCornerError
        pre_sort_refused = type(exc).__name__ == "UnknownCornerError"
    assert pre_sort_refused
    pending_bag = pending_station.open_bag(bag_id="pending_bag")
    pending_station.add_voucher("pending_bag", v_unknown)
    assert pending_station.deliver("pending_bag", CLASSROOM)["status"] == UNKNOWN
    check("unknown_region_stays_pending", {"status": v_unknown.status, "pre_sort_refused": True})

    # ---- Old unknown mixed stock cannot be repaired ----
    legacy = pending_station.open_bag(bag_id="legacy_mixed", unknown_mixed=True)
    legacy_blocked = pending_station.deliver("legacy_mixed", SIMULATION)
    assert legacy_blocked["status"] == "blocked" and legacy_blocked["reason"] == "old_mixed_stock_unrecoverable"
    check("old_unknown_mixed_unrecoverable", {"bag": "legacy_mixed", "reason": legacy_blocked["reason"]})

    # ---- Each withdrawal deducts the specified real bag; recovery by old receipt ----
    weight_station = studio.collection_station(LESSON_CALIBRATION)
    gw = weight_station.pre_sort([v_jia], CLASSROOM, bag_id="weight_bag")
    weight_station.get_bag("weight_bag").remaining_units = 5
    first = weight_station.deliver("weight_bag", CLASSROOM, units=2)
    assert first["status"] == "delivered" and first["remaining_units"] == 3
    over = False
    try:
        weight_station.deliver("weight_bag", CLASSROOM, units=9)
    except InsufficientWeightError:
        over = True
    assert over
    recovered = weight_station.recover(first["issue_id"])
    assert recovered["status"] == "recovered_per_old_receipt"
    assert weight_station.get_bag("weight_bag").remaining_units == 5
    check(
        "withdrawal_deducts_real_bag_and_recovery_by_receipt",
        {"remaining_after_recover": 5, "issue": first["issue_id"]},
    )

    # ---- Report the bags that were actually withdrawn ----
    # "请查实际领去的袋号": list the real bag numbers that were handed over,
    # across every station used in this narrative, with what left each bag.
    delivered: list[str] = []
    withdrawals: list[dict[str, Any]] = []
    for st in (station, relabel_station, whole_station, compose_station, pending_station, weight_station):
        for bag_id in st.delivered_bag_ids():
            bag = st.get_bag(bag_id)
            if bag_id not in delivered:
                delivered.append(bag_id)
            for issue in bag.issues:
                if not issue.recovered:
                    withdrawals.append(
                        {
                            "bag_id": issue.bag_id,
                            "destination": issue.destination,
                            "units": issue.units,
                            "issue_id": issue.issue_id,
                            "receipt_refs": list(issue.receipt_refs),
                        }
                    )
    assert delivered, "at least one bag must have been withdrawn in the narrative"
    check(
        "report_actually_withdrawn_bags",
        {"delivered_bag_ids": sorted(delivered), "withdrawals": withdrawals},
    )

    return checks


def run_recycling_acceptance(studio: FontStudio) -> dict[str, Any]:
    checks = run_recycling_narrative(studio)
    delivered: list[str] = []
    for check in checks:
        delivered.extend(check.get("delivered_bag_ids", []))
    return {"ok": True, "delivered_bag_ids": sorted(set(delivered)), "recycling_checks": checks}
