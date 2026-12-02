"""Restricted declarative grid-font importer and safe subtitle compositor."""

from .errors import (
    BudgetExceeded,
    CanvasOverflow,
    CycleDetected,
    DestinationNotPermittedError,
    InsufficientWeightError,
    MixedBagImmutableError,
    PackageFormatError,
    PackageQuotaError,
    RecyclingError,
    StaleAdmissionError,
    StaleReceiptError,
    StudioError,
    UnknownBagError,
    UnknownCornerError,
)
from .studio import FontStudio
from .recycling import (
    CLASSROOM,
    SIMULATION,
    UNKNOWN,
    Bag,
    CollectionStation,
    Corner,
    InkCalibration,
    Region,
    Voucher,
    allowed_destinations,
    ink_contacts,
    make_voucher,
    touched_inks,
    verify_voucher,
)

# Descriptive aliases for integrators looking for an importer/compositor.
FontImporter = FontStudio
SubtitleCompositor = FontStudio
from .profiles import LayoutProfile, MachinePolicy

__all__ = [
    "FontStudio",
    "FontImporter",
    "SubtitleCompositor",
    "LayoutProfile",
    "MachinePolicy",
    "StudioError",
    "PackageFormatError",
    "PackageQuotaError",
    "StaleAdmissionError",
    "BudgetExceeded",
    "CanvasOverflow",
    "CycleDetected",
    "RecyclingError",
    "UnknownCornerError",
    "StaleReceiptError",
    "DestinationNotPermittedError",
    "InsufficientWeightError",
    "UnknownBagError",
    "MixedBagImmutableError",
    "Region",
    "Corner",
    "Voucher",
    "InkCalibration",
    "CollectionStation",
    "Bag",
    "CLASSROOM",
    "SIMULATION",
    "UNKNOWN",
    "ink_contacts",
    "touched_inks",
    "allowed_destinations",
    "make_voucher",
    "verify_voucher",
]

__version__ = "1.0.0"
