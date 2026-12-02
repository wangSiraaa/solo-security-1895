from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from .errors import (
    DestinationNotPermittedError,
    InsufficientWeightError,
    MixedBagImmutableError,
    StaleReceiptError,
    UnknownBagError,
    UnknownCornerError,
)

# ---------------------------------------------------------------------------
# Fictional paper-edge recycling vouchers and collection-station ledger.
#
# This module is the offline, simulation-only counterpart of the "paper
# corners / synthetic inks" lesson.  It never performs any real pulping or
# chemical operation: it only reads the integer ink footprints already
# recorded by a locked layout (``lock["glyph_results"]``) and applies pure
# bookkeeping rules.  The studio's existing ``lock_layout`` / ``read_canvas``
# entry points remain the only way ink contact is established.
# ---------------------------------------------------------------------------

# Destination categories.  ``classroom`` only accepts ordinary paper; sealed
# ink corners may never be signed into it.
CLASSROOM = "classroom"
SIMULATION = "simulation"

# Destinations available to a corner whose inks are fully unknown; the whole
# decision is deferred until the print run and region are proven.
UNKNOWN = "pending_verification"


@dataclass(frozen=True)
class Region:
    """A named, half-open rectangular corner on a locked canvas."""

    x0: int
    y0: int
    x1: int
    y1: int

    def __post_init__(self) -> None:
        if self.x1 <= self.x0 or self.y1 <= self.y0:
            raise ValueError("region must have positive width and height")
        if min(self.x0, self.y0, self.x1, self.y1) < 0:
            raise ValueError("region coordinates must be non-negative")

    def contains(self, x: int, y: int) -> bool:
        return self.x0 <= x < self.x1 and self.y0 <= y < self.y1

    def validate_against(self, width: int, height: int) -> None:
        if self.x1 > width or self.y1 > height:
            raise ValueError(
                f"region {self.to_list()} lies outside a {width}x{height} canvas"
            )

    def to_list(self) -> list[int]:
        return [self.x0, self.y0, self.x1, self.y1]

    def to_dict(self) -> dict[str, int]:
        return {"x0": self.x0, "y0": self.y0, "x1": self.x1, "y1": self.y1}


def _region_from(value: Region | Iterable[int] | Mapping[str, int]) -> Region:
    if isinstance(value, Region):
        return value
    if isinstance(value, Mapping):
        return Region(int(value["x0"]), int(value["y0"]), int(value["x1"]), int(value["y1"]))
    xs = list(value)
    if len(xs) != 4:
        raise ValueError("region must be [x0, y0, x1, y1]")
    return Region(int(xs[0]), int(xs[1]), int(xs[2]), int(xs[3]))


# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class InkCalibration:
    """The calibration table: the categories each ink may go to *on its own*."""

    default: frozenset[str] = frozenset({CLASSROOM, SIMULATION})
    per_ink: Mapping[str, frozenset[str]] = field(default_factory=dict)

    def allowed_for_ink(self, ink: str) -> frozenset[str]:
        return frozenset(self.per_ink.get(ink, self.default))

    def is_sealed(self, ink: str) -> bool:
        # A sealed ink is one that may not enter the ordinary classroom.
        return CLASSROOM not in self.allowed_for_ink(ink)

    def sealed_inks(self) -> frozenset[str]:
        return frozenset(ink for ink in self.per_ink if self.is_sealed(ink))

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "InkCalibration":
        default = frozenset(raw.get("default", [CLASSROOM, SIMULATION]))
        per_ink = {
            str(ink): frozenset(destinations)
            for ink, destinations in raw.get("per_ink", {}).items()
        }
        return cls(default=default, per_ink=per_ink)


# ---------------------------------------------------------------------------


def ink_contacts(lock: Mapping[str, Any], region: Region) -> dict[str, list[list[int]]]:
    """Return every ink that *actually* inked cells inside ``region``.

    Ink contact is read straight from the locked edition's recorded
    per-glyph footprints, so it is a real observation of the locked layout,
    not a guess from the raster.
    """

    if "canvas" in lock:
        region.validate_against(lock["canvas"]["width"], lock["canvas"]["height"])
    contacts: dict[str, list[list[int]]] = {}
    for glyph in lock.get("glyph_results", []):
        ink = str(glyph.get("ink") or glyph.get("rendered_char"))
        cells = [list(cell) for cell in glyph.get("footprint", []) if region.contains(cell[0], cell[1])]
        if cells:
            contacts.setdefault(ink, []).extend(cells)
    return {ink: sorted(cells, key=lambda c: (c[1], c[0])) for ink, cells in contacts.items()}


def touched_inks(lock: Mapping[str, Any], region: Region) -> list[str]:
    return sorted(ink_contacts(lock, region))


def allowed_destinations(inks: Iterable[str], calibration: InkCalibration) -> frozenset[str]:
    """A region's destinations are the destinations compatible with *all* inks.

    A blank region (no inks) is ordinary paper and keeps the calibration
    default.  A sealed ink narrows the shared set (e.g. to simulation only).
    """

    ink_set = list(inks)
    if not ink_set:
        return frozenset(calibration.default)
    shared = frozenset(calibration.default)
    for ink in ink_set:
        shared &= calibration.allowed_for_ink(ink)
    return shared


# ---------------------------------------------------------------------------


@dataclass
class Corner:
    """A named waste corner with its own custody number (保管号)."""

    name: str
    custody_no: str
    region: Region
    source_lock_id: str | None = None
    # Whether the print run and region were ever *really* used.  When False the
    # destination simply stays pending verification; nothing is assumed.
    verified: bool = False
    weight_units: int = 1
    # Already sealed inside its own small bag as a whole unit.
    sealed_unit: bool = False

    def __post_init__(self) -> None:
        if self.weight_units < 1:
            raise ValueError("a corner must carry at least one weight unit")

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "Corner":
        return cls(
            name=str(raw["name"]),
            custody_no=str(raw["custody_no"]),
            region=_region_from(raw["region"]),
            source_lock_id=raw.get("print_run"),
            verified=bool(raw.get("verified", False)),
            weight_units=int(raw.get("weight_units", raw.get("weight", 1))),
            sealed_unit=bool(raw.get("sealed_unit", False)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "custody_no": self.custody_no,
            "region": self.region.to_dict(),
            "print_run": self.source_lock_id,
            "verified": self.verified,
            "weight_units": self.weight_units,
            "sealed_unit": self.sealed_unit,
        }


@dataclass
class Voucher:
    """A recycling voucher binding one corner to one verifiable print run."""

    custody_no: str
    corner_name: str
    region: Region
    lock_id: str | None
    inks: list[str]
    allowed: frozenset[str]
    status: str  # verified | pending_verification
    weight_units: int = 1

    @property
    def verified(self) -> bool:
        return self.status == "verified"

    @property
    def sealed(self) -> bool:
        return CLASSROOM not in self.allowed

    def to_dict(self) -> dict[str, Any]:
        return {
            "custody_no": self.custody_no,
            "corner_name": self.corner_name,
            "region": self.region.to_dict(),
            "print_run": self.lock_id,
            "inks": self.inks,
            "allowed_destinations": sorted(self.allowed),
            "sealed": self.sealed,
            "status": self.status,
            "weight_units": self.weight_units,
        }


def make_voucher(corner: Corner, lock: Mapping[str, Any] | None, calibration: InkCalibration) -> Voucher:
    """Issue a voucher from a corner and the *actual* locked edition.

    If the print run or the region was never really used, the voucher is
    explicit about it and the destination stays pending verification.
    """

    if not corner.verified or corner.source_lock_id is None or lock is None:
        return Voucher(
            custody_no=corner.custody_no,
            corner_name=corner.name,
            region=corner.region,
            lock_id=None,
            inks=[],
            allowed=frozenset(),
            status=UNKNOWN,
            weight_units=corner.weight_units,
        )

    if lock.get("lock_id") != corner.source_lock_id:
        # The supplied edition is not the one the corner claims to come from.
        return Voucher(
            custody_no=corner.custody_no,
            corner_name=corner.name,
            region=corner.region,
            lock_id=None,
            inks=[],
            allowed=frozenset(),
            status=UNKNOWN,
            weight_units=corner.weight_units,
        )

    inks = touched_inks(lock, corner.region)
    allowed = allowed_destinations(inks, calibration)
    return Voucher(
        custody_no=corner.custody_no,
        corner_name=corner.name,
        region=corner.region,
        lock_id=str(lock["lock_id"]),
        inks=inks,
        allowed=allowed,
        status="verified",
        weight_units=corner.weight_units,
    )


def verify_voucher(
    voucher: Voucher,
    current_lock: Mapping[str, Any] | None,
    calibration: InkCalibration,
) -> dict[str, Any]:
    """Verify a voucher against the *current* print run.

    An old voucher used against a new edition that stamps sealed ink at the
    same region must be blocked (``StaleReceiptError``), because delivering on
    the old paper would mis-issue the corner.
    """

    if not voucher.verified:
        return {"valid": False, "status": UNKNOWN, "custody_no": voucher.custody_no}

    if current_lock is None or current_lock.get("lock_id") != voucher.lock_id:
        raise StaleReceiptError(
            voucher.corner_name,
            voucher.lock_id,
            current_lock.get("lock_id") if current_lock else None,
        )

    inks = touched_inks(current_lock, voucher.region)
    if inks != voucher.inks:
        raise StaleReceiptError(voucher.corner_name, voucher.lock_id, voucher.lock_id)

    return {
        "valid": True,
        "status": "verified",
        "custody_no": voucher.custody_no,
        "corner_name": voucher.corner_name,
        "print_run": voucher.lock_id,
        "inks": inks,
        "allowed_destinations": sorted(voucher.allowed),
    }


# ---------------------------------------------------------------------------


@dataclass
class Issue:
    """A delivery of teaching material taken out of a specific real bag."""

    issue_id: str
    bag_id: str
    destination: str
    units: int
    receipt_refs: list[str]
    recovered: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "issue_id": self.issue_id,
            "bag_id": self.bag_id,
            "destination": self.destination,
            "units": self.units,
            "receipt_refs": list(self.receipt_refs),
            "recovered": self.recovered,
        }


@dataclass
class Bag:
    bag_id: str
    vouchers: list[Voucher] = field(default_factory=list)
    mixed: bool = False
    # An old bag that was already mixed with unknown waste corners before the
    # station existed.  It cannot be retroactively re-sorted.
    unknown_mixed: bool = False
    whole_bag_only: bool = False
    remaining_units: int = 0
    issues: list[Issue] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.issues and not self.unknown_mixed:
            self.remaining_units = self.total_units()

    def total_units(self) -> int:
        return sum(v.weight_units for v in self.vouchers) if self.vouchers else 0

    def pending(self) -> bool:
        return any(not v.verified for v in self.vouchers)

    def common_destinations(self) -> frozenset[str]:
        if self.unknown_mixed or not self.vouchers or self.pending():
            return frozenset()
        shared = frozenset({CLASSROOM, SIMULATION})
        for v in self.vouchers:
            shared &= v.allowed
        return shared

    def to_dict(self) -> dict[str, Any]:
        return {
            "bag_id": self.bag_id,
            "corners": [
                {
                    "custody_no": v.custody_no,
                    "corner_name": v.corner_name,
                    "allowed_destinations": sorted(v.allowed),
                    "status": v.status,
                    "weight_units": v.weight_units,
                }
                for v in self.vouchers
            ],
            "mixed": self.mixed,
            "unknown_mixed": self.unknown_mixed,
            "whole_bag_only": self.whole_bag_only,
            "common_destinations": sorted(self.common_destinations()),
            "remaining_units": self.remaining_units,
            "total_units": self.total_units(),
            "issues": [issue.to_dict() for issue in self.issues],
        }


class CollectionStation:
    """Independent ledger for bags of named waste corners.

    Each bag independently records which named corners it holds, the
    destinations agreed for it, and the remaining deliverable weight.  Every
    withdrawal deducts from the *specified real bag*.  A truly mixed bag keeps
    only the whole-bag common destinations and cannot be relabelled back into
    clean corners that no longer exist.
    """

    def __init__(self, calibration: InkCalibration | None = None):
        self.calibration = calibration or InkCalibration()
        self._bags: dict[str, Bag] = {}
        self._corner_to_bag: dict[str, str] = {}
        self._issue_seq = 0
        self._bag_seq = 0

    # ---------- creation ----------

    def _next_bag_id(self) -> str:
        self._bag_seq += 1
        return f"bag_{self._bag_seq:03d}"

    def open_bag(
        self,
        *,
        bag_id: str | None = None,
        whole_bag_only: bool = False,
        unknown_mixed: bool = False,
    ) -> Bag:
        bid = bag_id or self._next_bag_id()
        if bid in self._bags:
            raise ValueError(f"bag {bid!r} already exists")
        bag = Bag(bag_id=bid, whole_bag_only=whole_bag_only, unknown_mixed=unknown_mixed)
        self._bags[bid] = bag
        return bag

    def add_voucher(self, bag_id: str, voucher: Voucher, *, weight_units: int | None = None, mix: bool = False) -> Bag:
        bag = self._get_bag(bag_id)
        if weight_units is not None:
            voucher.weight_units = weight_units
        if voucher.custody_no in self._corner_to_bag:
            raise ValueError(f"custody {voucher.custody_no!r} is already in a bag")
        bag.vouchers.append(voucher)
        self._corner_to_bag[voucher.custody_no] = bag_id
        if mix:
            bag.mixed = True
        # Only recompute the deliverable weight while nothing has been issued;
        # once material has left the bag, later additions must not silently
        # erase the deduction already taken from this real bag.
        if not bag.issues:
            bag.remaining_units = bag.total_units()
        return bag

    def pre_sort(
        self,
        vouchers: Iterable[Voucher],
        destination: str,
        *,
        bag_id: str | None = None,
    ) -> Bag:
        """Plan A: make a dedicated small bag by compatible destination.

        Every corner must individually allow ``destination``.  Old stock that
        was already mixed with unknown corners cannot be repaired this way.
        """

        vs = list(vouchers)
        if any(not v.verified for v in vs):
            raise UnknownCornerError(vs[0].corner_name if vs else "?")
        bad = [v for v in vs if destination not in v.allowed]
        if bad:
            raise DestinationNotPermittedError(
                bag_id or "<new bag>", destination, frozenset().union(*(v.allowed for v in vs))
            )
        bag = self.open_bag(bag_id=bag_id)
        for v in vs:
            self.add_voucher(bag.bag_id, v)
        return bag

    def compose(
        self,
        vouchers: Iterable[Voucher],
        *,
        bag_id: str | None = None,
        whole_bag_only: bool = False,
        empty_box: bool = True,
        paperwork: bool = True,
        paper_type_ok: bool = True,
    ) -> dict[str, Any]:
        """Plan B: compose named finished bags from separately held corners.

        Both methods deliver a bag only when paper type, an empty box, and the
        paperwork are all ready; otherwise the result is deferred.
        """

        vs = list(vouchers)
        if not empty_box or not paperwork or not paper_type_ok:
            missing = []
            if not empty_box:
                missing.append("missing_empty_box")
            if not paperwork:
                missing.append("missing_paperwork")
            if not paper_type_ok:
                missing.append("paper_type_not_ready")
            return {
                "status": "deferred",
                "reason": "missing_empty_box" if not empty_box else "missing_paperwork_or_paper_type",
                "missing": missing,
                "corners": [v.custody_no for v in vs],
            }
        bag = self.open_bag(bag_id=bag_id, whole_bag_only=whole_bag_only)
        for v in vs:
            self.add_voucher(bag.bag_id, v)
        return {
            "status": "composed",
            "bag_id": bag.bag_id,
            "units": bag.total_units(),
            "common_destinations": sorted(bag.common_destinations()),
        }

    # ---------- inspection ----------

    def _get_bag(self, bag_id: str) -> Bag:
        bag = self._bags.get(bag_id)
        if bag is None:
            raise UnknownBagError(bag_id)
        return bag

    def get_bag(self, bag_id: str) -> Bag:
        return self._get_bag(bag_id)

    def bag_report(self, bag_id: str) -> dict[str, Any]:
        return self._get_bag(bag_id).to_dict()

    def verify_bag(self, bag_id: str) -> dict[str, Any]:
        """Verify a separate, not-yet-merged bag corner by corner.

        A mixed bag is verified as a whole through its common destinations;
        relabelling is never accepted as a substitute for real sorting.
        """

        bag = self._get_bag(bag_id)
        if bag.mixed or bag.unknown_mixed:
            return {
                "bag_id": bag.bag_id,
                "mode": "whole_bag",
                "mixed": bag.mixed,
                "unknown_mixed": bag.unknown_mixed,
                "common_destinations": sorted(bag.common_destinations()),
                "status": "unrecoverable" if bag.unknown_mixed else "mixed",
            }
        return {
            "bag_id": bag.bag_id,
            "mode": "per_corner",
            "corners": [
                {
                    "custody_no": v.custody_no,
                    "corner_name": v.corner_name,
                    "status": v.status,
                    "allowed_destinations": sorted(v.allowed),
                }
                for v in bag.vouchers
            ],
            "status": "verified" if all(v.verified for v in bag.vouchers) else UNKNOWN,
        }

    # ---------- delivery / withdrawal ----------

    def deliver(
        self,
        bag_id: str,
        destination: str,
        *,
        units: int | None = None,
        empty_box: bool = True,
        paperwork: bool = True,
        paper_type_ok: bool = True,
    ) -> dict[str, Any]:
        bag = self._get_bag(bag_id)

        if bag.unknown_mixed:
            return {
                "status": "blocked",
                "reason": "old_mixed_stock_unrecoverable",
                "bag_id": bag.bag_id,
            }
        if bag.pending():
            return {
                "status": UNKNOWN,
                "reason": "print_run_or_region_unverified",
                "bag_id": bag.bag_id,
            }
        if not (empty_box and paperwork and paper_type_ok):
            return {
                "status": "deferred",
                "reason": "missing_empty_box" if not empty_box else "missing_paperwork_or_paper_type",
                "bag_id": bag.bag_id,
            }

        common = bag.common_destinations()
        if destination not in common:
            return {
                "status": "blocked",
                "reason": "destination_not_permitted",
                "bag_id": bag.bag_id,
                "destination": destination,
                "common_destinations": sorted(common),
            }

        wanted = bag.remaining_units if units is None else int(units)
        if wanted > bag.remaining_units:
            raise InsufficientWeightError(bag.bag_id, wanted, bag.remaining_units)
        if bag.whole_bag_only and wanted != bag.remaining_units:
            return {
                "status": "blocked",
                "reason": "whole_bag_only",
                "bag_id": bag.bag_id,
                "remaining_units": bag.remaining_units,
            }
        if wanted <= 0:
            return {"status": "blocked", "reason": "nothing_left", "bag_id": bag.bag_id}

        bag.remaining_units -= wanted
        self._issue_seq += 1
        issue = Issue(
            issue_id=f"issue_{self._issue_seq:03d}",
            bag_id=bag.bag_id,
            destination=destination,
            units=wanted,
            receipt_refs=[v.custody_no for v in bag.vouchers],
        )
        bag.issues.append(issue)
        return {
            "status": "delivered",
            "bag_id": bag.bag_id,
            "units": wanted,
            "destination": destination,
            "common_destinations": sorted(common),
            "issue_id": issue.issue_id,
            "remaining_units": bag.remaining_units,
        }

    def recover(self, issue_id: str) -> dict[str, Any]:
        """Recover already-issued teaching material, handled by the old receipt.

        Recovery references the original issue receipt and credits the same
        real bag; it never invents clean corners that no longer exist.
        """

        for bag in self._bags.values():
            for issue in bag.issues:
                if issue.issue_id == issue_id:
                    if issue.recovered:
                        return {"status": "already_recovered", "issue": issue.to_dict()}
                    issue.recovered = True
                    bag.remaining_units += issue.units
                    return {
                        "status": "recovered_per_old_receipt",
                        "issue_id": issue.issue_id,
                        "bag_id": bag.bag_id,
                        "units": issue.units,
                        "receipt_refs": list(issue.receipt_refs),
                        "remaining_units": bag.remaining_units,
                    }
        raise UnknownBagError(f"issue {issue_id!r}")

    def relabel(self, bag_id: str, labels: Iterable[str]) -> dict[str, Any]:
        """Attempt to correct a paper label.

        This is deliberately refused for a truly mixed bag: a corrected label
        cannot split it back into clean corners that do not exist.
        """

        bag = self._get_bag(bag_id)
        if bag.mixed or bag.unknown_mixed:
            raise MixedBagImmutableError(
                f"bag {bag.bag_id} is truly mixed; relabelling cannot re-sort it"
            )
        return {
            "status": "relabelled",
            "bag_id": bag.bag_id,
            "labels": list(labels),
            "note": "unmerged bag; corners remain individually verifiable",
        }

    # ---------- summary ----------

    def delivered_bag_ids(self) -> list[str]:
        return sorted(
            bag.bag_id for bag in self._bags.values() if any(not i.recovered for i in bag.issues)
        )

    def report(self) -> dict[str, Any]:
        return {
            "bags": {bag_id: bag.to_dict() for bag_id, bag in sorted(self._bags.items())},
            "delivered_bag_ids": self.delivered_bag_ids(),
        }

    def __getitem__(self, bag_id: str) -> Bag:
        return self._get_bag(bag_id)
