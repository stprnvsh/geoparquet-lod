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
    gpu_soa: bool = False              # M2: also emit GeoArrow struct-of-arrays geometry columns
    gpu_quantize: bool = False         # M5: also embed a quantized int32 gpu_geometry blob
    gpu_quantize_bits: int = 24        # M5: quantization grid resolution per axis
    gpu_tessellate: bool = False       # M7: also embed pre-tessellated polygon meshes (tess_mesh)
    tile_pyramid: bool = False         # M4: also embed a {z}/{x}/{y} -> row-group directory
    tile_pyramid_max_depth: int = 10   # M4: cap directory depth above minzoom (then fall back)


@dataclass
class OrderingCfg:
    curve: str = "hilbert"            # hilbert | z | morton | geohash | s2 | h3 | none
    sort_point: str = "centroid"
    engine: str | None = None         # pick an ordering engine; None => curve default
    resolution: int | None = None     # DGGS curves (geohash/s2/h3): cell resolution; None => finest


@dataclass
class CellColumnCfg:
    """A DGGS cell-id column added to the output (§7.4 cell index)."""
    column: str                       # output column name, e.g. "h3_8"
    system: str                       # s2 | h3 | geohash
    resolution: int | None = None     # cell level/resolution (None => finest)
    engine: str | None = None         # pick an encoder engine; None => system default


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
    engine: str | None = None         # pick a builder engine; None => kind default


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
    cell_columns: list[CellColumnCfg] = field(default_factory=list)
    indexes: list[IndexCfg] = field(default_factory=list)
    descriptor: dict = field(default_factory=dict)   # M0: human-authored dataset-descriptor fields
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
        cell_columns = [
            CellColumnCfg(column=c["column"], system=c["system"],
                          resolution=c.get("resolution"), engine=c.get("engine"))
            for c in (d.get("cell_columns") or [])
        ]
        indexes = [IndexCfg(kind=i["kind"], params=i.get("params", {}), engine=i.get("engine"))
                   for i in (d.get("indexes") or [])]
        fp = FingerprintCfg(**(d.get("fingerprint") or {}))
        return cls(
            output=out, ordering=order, selection_bands=bands,
            geometric_levels=levels, cell_columns=cell_columns, indexes=indexes,
            descriptor=d.get("descriptor") or {},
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
