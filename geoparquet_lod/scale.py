"""Scale-range semantics (format spec §4.7).

All scale ranges in GP-LOD are **half-open** ``[min_scale, max_scale)`` interpreted as
scale *denominators* (larger denominator = coarser / further out, §6.1).  A shared
boundary between two abutting bands belongs to the band for which it is ``min_scale``
(the *coarser* band) — "coarser-owns-boundary".  Tier-1 visibility uses the matching
test ``vis_min_scale <= S < vis_max_scale`` (§6.1).
"""
from __future__ import annotations

from dataclasses import dataclass

# RECOMMENDED sentinel for the coarsest band's exclusive upper edge (§4.7).
# Must stay finite so Tier-1 numeric range-pruning keeps working.
SENTINEL_MAX_SCALE: float = 1e12


class ContiguityError(ValueError):
    """Raised when bands overlap or leave an interior gap (§4.7, §5.4, §6.4.1)."""


@dataclass(frozen=True)
class ScaleRange:
    """A half-open scale-denominator interval ``[min_scale, max_scale)`` (§4.7)."""

    min_scale: float
    max_scale: float

    def __post_init__(self) -> None:
        if not (self.min_scale < self.max_scale):
            raise ValueError(
                f"min_scale ({self.min_scale}) must be < max_scale ({self.max_scale})"
            )

    def contains(self, s: float) -> bool:
        """Half-open membership: ``min_scale <= s < max_scale`` (§4.7)."""
        return self.min_scale <= s < self.max_scale

    def as_dict(self) -> dict:
        return {"min_scale": self.min_scale, "max_scale": self.max_scale}

    @classmethod
    def from_dict(cls, d: dict) -> "ScaleRange":
        return cls(float(d["min_scale"]), float(d["max_scale"]))


def validate_contiguous(ranges: list[ScaleRange], *, axis: str) -> list[ScaleRange]:
    """Validate contiguity + non-overlap under the half-open convention (§4.7).

    Bands are returned sorted fine->coarse (ascending ``min_scale``).  Consecutive
    bands MUST touch exactly (``prev.max_scale == next.min_scale``); an interior gap
    or an overlap is malformed.  Scales outside ``[first.min, last.max)`` are
    uncovered (selection: not governed; geometric: fall back to primary, §5.4).
    """
    if not ranges:
        return []
    ordered = sorted(ranges, key=lambda r: r.min_scale)
    for a, b in zip(ordered, ordered[1:]):
        if b.min_scale < a.max_scale:
            raise ContiguityError(
                f"{axis}: ranges overlap — {a.as_dict()} and {b.as_dict()} share "
                f"scales [{b.min_scale}, {a.max_scale}). Under the half-open rule "
                f"(§4.7) abutting bands must touch, not overlap."
            )
        if b.min_scale > a.max_scale:
            raise ContiguityError(
                f"{axis}: interior gap between {a.as_dict()} and {b.as_dict()} "
                f"— scales [{a.max_scale}, {b.min_scale}) covered by no band. "
                f"Bands MUST be contiguous (§4.7)."
            )
    return ordered


def select_range(ranges: list[ScaleRange], s: float) -> int | None:
    """Index of the (unique) half-open range containing ``s``, or None (§5.5/§6.6)."""
    for i, r in enumerate(ranges):
        if r.contains(s):
            return i
    return None
