"""Processing receipt + source fingerprint (§4.6, §W9, §W10)."""
from __future__ import annotations

import datetime
import hashlib

import numpy as np
import shapely


def fingerprint(*, scope: str, input_path: str | None = None,
                geoms: np.ndarray | None = None, attrs=None,
                algorithm: str = "sha256") -> dict:
    """Source fingerprint (§4.6.1).  Requires a full read of the input."""
    if algorithm != "sha256":
        raise ValueError("only sha256 is supported")
    h = hashlib.sha256()
    if scope == "input_file":
        if input_path is None:
            raise ValueError("scope=input_file requires input_path")
        with open(input_path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    elif scope == "canonical_geometry":
        if geoms is None:
            raise ValueError("scope=canonical_geometry requires geoms")
        for wkb in shapely.to_wkb(geoms):
            h.update(wkb)
        if attrs is not None:
            h.update(attrs.to_csv(index=False).encode("utf-8"))
    else:
        raise ValueError(f"unknown fingerprint scope {scope!r}")
    return {"algorithm": algorithm, "value": h.hexdigest(), "scope": scope}


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_processing(*, writer: str, mode: str, source: dict, ordering_applied: dict,
                     simplification_crs: str | None, selection_bands: list[dict],
                     geometric_levels_built: list[dict], indexes_built: list[dict],
                     substitutions: list[dict], written_at: str) -> dict:
    """Assemble the ``processing`` receipt (§4.6)."""
    proc = {
        "writer": writer,
        "spec_version": "0.1.1",
        "written_at": written_at,
        "mode": mode,
        "source": source,
        "ordering_applied": ordering_applied,
        "selection_bands": selection_bands,
        "geometric_levels_built": geometric_levels_built,
        "indexes_built": indexes_built,
        "substitutions": substitutions,
    }
    if simplification_crs is not None:
        proc["simplification_crs"] = simplification_crs
    return proc
