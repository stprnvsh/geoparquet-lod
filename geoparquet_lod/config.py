"""Writer configuration object (writer spec §W2.2).

Loadable from a dict or YAML with identical semantics.  Validated before processing:
referenced columns must exist, scale ranges must be contiguous + non-overlapping
under the half-open convention (§4.7).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .scale import ScaleRange, validate_contiguous


@dataclass
class OutputCfg:
    primary_column: str = "geometry"
    canonical_crs: str = "EPSG:4326"          # output/primary-geometry CRS (§4.1)
    simplification_crs: str | None = None      # planar tolerance CRS (§5.2); None => canonical
    row_group_rows: int = 75000
    bbox_column: str = "bbox"
    compression: str = "zstd"          # zstd (spec default) | snappy | gzip | none (W4.5)


@dataclass
class OrderingCfg:
    curve: str = "hilbert"
    sort_point: str = "centroid"


@dataclass
class SelectionBand:
    range: ScaleRange
    authored_in: str                 # "sql" | "ast" | "columns"
    sql: str | None = None
    ast: dict | None = None
    columns: str | None = None       # name of a precomputed boolean column

    def __post_init__(self):
        if self.authored_in not in ("sql", "ast", "columns"):
            raise ValueError(f"authored_in must be sql|ast|columns, got {self.authored_in!r}")
        if self.authored_in == "sql" and self.sql is None:
            raise ValueError("authored_in=sql requires 'sql'")
        if self.authored_in == "ast" and self.ast is None:
            raise ValueError("authored_in=ast requires 'ast'")
        if self.authored_in == "columns" and self.columns is None:
            raise ValueError("authored_in=columns requires 'columns'")


@dataclass
class GeometricLevel:
    column: str
    range: ScaleRange
    method: str
    method_params: dict = field(default_factory=dict)
    backend: str | None = None


@dataclass
class IndexCfg:
    kind: str
    params: dict = field(default_factory=dict)


@dataclass
class FingerprintCfg:
    algorithm: str = "sha256"
    scope: str = "input_file"        # "input_file" | "canonical_geometry"


@dataclass
class WriterConfig:
    output: OutputCfg = field(default_factory=OutputCfg)
    ordering: OrderingCfg = field(default_factory=OrderingCfg)
    selection_bands: list[SelectionBand] = field(default_factory=list)
    geometric_levels: list[GeometricLevel] = field(default_factory=list)
    indexes: list[IndexCfg] = field(default_factory=list)
    mode: str = "strict"             # "strict" | "best_effort"
    fingerprint: FingerprintCfg = field(default_factory=FingerprintCfg)

    # --------------------------------------------------------------- loading
    @classmethod
    def from_dict(cls, d: dict) -> "WriterConfig":
        out = OutputCfg(**(d.get("output") or {}))
        order = OrderingCfg(**(d.get("ordering") or {}))
        bands = [
            SelectionBand(
                range=ScaleRange.from_dict(b["range"]),
                authored_in=b["authored_in"],
                sql=b.get("sql"),
                ast=b.get("ast"),
                columns=b.get("columns"),
            )
            for b in (d.get("selection_bands") or [])
        ]
        levels = [
            GeometricLevel(
                column=g["column"],
                range=ScaleRange.from_dict(g["range"]),
                method=g["method"],
                method_params=g.get("method_params", {}),
                backend=g.get("backend"),
            )
            for g in (d.get("geometric_levels") or [])
        ]
        indexes = [IndexCfg(kind=i["kind"], params=i.get("params", {})) for i in (d.get("indexes") or [])]
        fp = FingerprintCfg(**(d.get("fingerprint") or {}))
        return cls(
            output=out, ordering=order, selection_bands=bands,
            geometric_levels=levels, indexes=indexes,
            mode=d.get("mode", "strict"), fingerprint=fp,
        )

    @classmethod
    def from_yaml(cls, path: str) -> "WriterConfig":
        import yaml
        with open(path) as fh:
            return cls.from_dict(yaml.safe_load(fh))

    @property
    def simplification_crs(self) -> str:
        return self.output.simplification_crs or self.output.canonical_crs

    # --------------------------------------------------------------- validation
    def validate(self, available_columns: set[str]) -> None:
        if self.mode not in ("strict", "best_effort"):
            raise ValueError(f"mode must be strict|best_effort, got {self.mode!r}")
        # Independent contiguity for each axis (§5.4 / §6.4.1).
        validate_contiguous([b.range for b in self.selection_bands], axis="selection_bands")
        validate_contiguous([g.range for g in self.geometric_levels], axis="geometric_levels")
        # Referenced columns must exist.
        for b in self.selection_bands:
            if b.authored_in == "columns" and b.columns not in available_columns:
                raise ValueError(f"selection band references missing column {b.columns!r}")
        # Generalized columns must not collide with existing columns.
        for g in self.geometric_levels:
            if g.column in available_columns:
                raise ValueError(f"geometric level column {g.column!r} already exists in input")
